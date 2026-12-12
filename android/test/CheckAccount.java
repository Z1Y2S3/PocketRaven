package cn.pocketraven;

import static cn.pocketraven.ChatGptSession.*;
import static cn.pocketraven.MobileModel.*;
import static java.nio.charset.StandardCharsets.UTF_8;

import java.io.*;
import java.net.*;
import java.security.*;
import java.security.cert.Certificate;
import java.security.interfaces.RSAPublicKey;
import java.util.*;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;

/** Run alone in a new JVM. HTTPS is entirely synthetic. Only the browser callback uses loopback. */
public final class CheckAccount {
  static KeyPair signingKey;
  static Map<String, String> authorization;
  static int calls, tokens;
  static boolean wrongNonce, redirect;
  static MobileModel cancelling;
  static boolean cancelBeforeOpen;
  static FakeHttps last;
  static final Set<String> states = new HashSet<>();

  static void check(boolean ok) {
    if (!ok) throw new AssertionError();
  }

  static Map<String, String> fields(String query) {
    Map<String, String> values = new HashMap<>();
    for (String entry : query.split("&")) {
      String[] parts = entry.split("=", 2);
      check(values.put(parts[0], URLDecoder.decode(parts[1], UTF_8)) == null);
    }
    return values;
  }

  static String signedId() throws Exception {
    long now = System.currentTimeMillis() / 1000;
    JSONObject claims =
        new JSONObject()
            .put("iss", ISSUER)
            .put("sub", "local-user")
            .put("aud", "test-client")
            .put("iat", now)
            .put("exp", now + 300)
            .put("nonce", wrongNonce ? "wrong" : authorization.get("nonce"));
    String input =
        encode("{\"alg\":\"RS256\",\"kid\":\"local\"}".getBytes(UTF_8))
            + "."
            + encode(claims.toString().getBytes(UTF_8));
    Signature sig = Signature.getInstance("SHA256withRSA");
    sig.initSign(signingKey.getPrivate());
    sig.update(input.getBytes(UTF_8));
    return input + "." + encode(sig.sign());
  }

  static String tokenResponse(String body) throws Exception {
    tokens++;
    Map<String, String> q = fields(body);
    check("test-client".equals(q.get("client_id")) && OPENAI.equals(q.get("resource")));
    JSONObject result = new JSONObject().put("token_type", "Bearer").put("expires_in", 600);
    if ("refresh_token".equals(q.get("grant_type"))) {
      check("refresh-one".equals(q.get("refresh_token")));
      return result.put("access_token", "token-two").put("refresh_token", "refresh-two").toString();
    }
    check("authorization_code".equals(q.get("grant_type")) && "test+code".equals(q.get("code")));
    check(authorization.get("redirect_uri").equals(q.get("redirect_uri")));
    String verifier = q.get("code_verifier");
    check(verifier.matches("[A-Za-z0-9_-]{43,128}"));
    String digest = encode(MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(UTF_8)));
    check(digest.equals(authorization.get("code_challenge")));
    return result
        .put("access_token", "token-one")
        .put("refresh_token", "refresh-one")
        .put("scope", authorization.get("scope"))
        .put("id_token", signedId())
        .toString();
  }

  static class FakeHttps extends HttpsURLConnection {
    final ByteArrayOutputStream body = new ByteArrayOutputStream();

    FakeHttps(URL u) {
      super(u);
      last = this;
      calls++;
      check(
          Arrays.asList(
                  "https://auth.openai.com/api/accounts/oauth/token",
                  "https://auth.openai.com/.well-known/jwks.json",
                  "https://api.openai.com/v1/responses",
                  "https://open.bigmodel.cn/api/paas/v4/chat/completions",
                  "https://api.deepseek.com/chat/completions")
              .contains(u.toString()));
    }

    public void connect() {}

    public void disconnect() {}

    public boolean usingProxy() {
      return false;
    }

    public String getCipherSuite() {
      return "mock";
    }

    public Certificate[] getLocalCertificates() {
      return null;
    }

    public Certificate[] getServerCertificates() {
      return null;
    }

    public void setRequestProperty(String key, String value) {
      super.setRequestProperty(key, value);
      if (cancelling != null && cancelBeforeOpen && "Content-Type".equals(key)) cancelling.close();
    }

    public OutputStream getOutputStream() {
      if (cancelling != null) {
        check(!cancelBeforeOpen);
        cancelling.close();
      }
      return body;
    }

    public String getHeaderField(String name) {
      return name.equalsIgnoreCase("Location") ? "https://elsewhere.invalid/" : null;
    }

    public int getResponseCode() {
      check(!getInstanceFollowRedirects() && !getUseCaches());
      if (body.size() > 0)
        check("POST".equals(getRequestMethod()) && fixedContentLength == body.size());
      return redirect ? 302 : 200;
    }

    public InputStream getInputStream() {
      check(!redirect);
      try {
        String path = url.getPath(), content = body.toString(UTF_8);
        String auth = getRequestProperty("Authorization");
        if (path.endsWith("/token")) {
          check(
              auth == null
                  && getRequestProperty("Content-Type")
                      .startsWith("application/x-www-form-urlencoded"));
          return new ByteArrayInputStream(tokenResponse(content).getBytes(UTF_8));
        }
        if (path.endsWith("jwks.json")) {
          check(auth == null && "GET".equals(getRequestMethod()));
          RSAPublicKey pub = (RSAPublicKey) signingKey.getPublic();
          JSONObject key =
              new JSONObject()
                  .put("kid", "local")
                  .put("kty", "RSA")
                  .put("n", encode(pub.getModulus().toByteArray()))
                  .put("e", encode(pub.getPublicExponent().toByteArray()));
          return new ByteArrayInputStream(
              new JSONObject().put("keys", new JSONArray().put(key)).toString().getBytes(UTF_8));
        }
        String key =
            url.getHost().equals("api.openai.com")
                ? "token-two"
                : url.getHost().equals("open.bigmodel.cn") ? "fake-" + GLM : "fake-" + DEEP;
        check(("Bearer " + key).equals(auth));
        JSONObject req = new JSONObject(content);
        if (path.endsWith("/responses")) {
          check(req.getBoolean("stream") && req.has("input"));
          String data =
              "data: {\"type\":\"response.output_text.delta\",\"delta\":\"已完成\"}\r\n\r\n"
                  + "data:"
                  + " {\"type\":\"response.completed\",\"response\":{\"status\":\"completed\"}}\r\n";
          return new ByteArrayInputStream(data.getBytes(UTF_8)) {
            public synchronized int read(byte[] dst, int off, int len) {
              if (available() == 0) throw new AssertionError("Read past final SSE event");
              return super.read(dst, off, Math.min(3, len));
            }
          };
        }
        check(!req.getBoolean("stream"));
        if (req.has("max_tokens")) {
          check(req.getInt("max_tokens") == 64 && getReadTimeout() == 12000);
          JSONArray messages = req.getJSONArray("messages");
          check(
              messages.length() == 1
                  && "请只回复好".equals(messages.getJSONObject(0).getString("content")));
        } else check(req.getJSONArray("messages").length() == 2 && getReadTimeout() == 45000);
        return new ByteArrayInputStream(
            "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"content\":\"已完成\"}}]}"
                .getBytes(UTF_8));
      } catch (Exception ex) {
        throw new AssertionError(ex);
      }
    }
  }

  static JSONObject login(MobileModel net, boolean badState) throws Exception {
    try (Socket browser = new Socket()) {
      JSONObject result =
          new ChatGptSession()
              .login(
                  net,
                  new JSONObject(),
                  "urn:uuid:test",
                  url -> {
                    check(url.startsWith("https://auth.openai.com/api/accounts/authorize?"));
                    authorization = fields(URI.create(url).getRawQuery());
                    String state = authorization.get("state");
                    check(
                        state.length() >= 43
                            && states.add(state)
                            && !state.equals(authorization.get("nonce")));
                    check(
                        authorization.get("nonce").length() >= 43
                            && "S256".equals(authorization.get("code_challenge_method")));
                    check(
                        REGISTER.equals(authorization.get("client_id"))
                            && !authorization.containsKey("code_verifier"));
                    URI target = URI.create(authorization.get("redirect_uri"));
                    check(
                        "http".equals(target.getScheme())
                            && "127.0.0.1".equals(target.getHost())
                            && "/auth/callback".equals(target.getPath()));
                    try {
                      browser.connect(
                          new InetSocketAddress(
                              InetAddress.getByAddress(new byte[] {127, 0, 0, 1}),
                              target.getPort()),
                          1500);
                      browser.setSoTimeout(2000);
                      String request =
                          "GET /auth/callback?client_id=test-client&code=test%2Bcode&state="
                              + (badState ? "wrong" : state)
                              + " HTTP/1.1\r\nHost: "
                              + target.getAuthority()
                              + "\r\n\r\n";
                      browser.getOutputStream().write(request.getBytes(UTF_8));
                    } catch (IOException e) {
                      throw new UncheckedIOException(e);
                    }
                  });
      check(new String(browser.getInputStream().readAllBytes(), UTF_8).startsWith("HTTP/1.1 200"));
      return result;
    }
  }

  public static void main(String[] args) throws Exception {
    URL.setURLStreamHandlerFactory(
        protocol -> {
          if (!protocol.equals("https") && !protocol.equals("http")) return null;
          return new URLStreamHandler() {
            protected URLConnection openConnection(URL u) {
              return new FakeHttps(u);
            }
          };
        });
    KeyPairGenerator gen = KeyPairGenerator.getInstance("RSA");
    gen.initialize(2048);
    signingKey = gen.generateKeyPair();
    MobileModel net = new MobileModel();
    JSONObject saved = login(net, false);
    check(
        saved.getString("access_token").equals("token-one")
            && "local-user".equals(saved.getString("sub")));
    check(renew(net, saved) == saved && tokens == 1);
    JSONObject renewed = renew(net, saved.put("expires", 0));
    check(renewed.getString("refresh_token").equals("refresh-two") && tokens == 2);
    try {
      login(net, true);
      throw new AssertionError("wrong state");
    } catch (Problem expected) {
      check(tokens == 2);
    }
    wrongNonce = true;
    try {
      login(net, false);
      throw new AssertionError("wrong nonce");
    } catch (GeneralSecurityException expected) {
      check(tokens == 3);
    }
    ChatGptSession flow = new ChatGptSession();
    try {
      flow.login(net, new JSONObject(), "urn:uuid:test", url -> flow.cancel());
      throw new AssertionError("cancelled login");
    } catch (SocketException expected) {
      check(tokens == 3);
    }
    for (String p : new String[] {GPT, GLM, DEEP}) {
      String body = payload(p, "demo", "测试", Collections.emptyList(), false).toString();
      String key = p.equals(GPT) ? renewed.getString("access_token") : "fake-" + p;
      String raw = net.request(endpoint(p), key, body, false);
      check("已完成".equals(answer(p, raw)));
    }
    for (String p : new String[] {GLM, DEEP}) {
      int previous = calls;
      net.testConnection(p, defaultModel(p), "fake-" + p);
      check(calls == previous + 1);
    }
    for (boolean early : new boolean[] {true, false}) {
      cancelling = new MobileModel();
      cancelBeforeOpen = early;
      try {
        cancelling.request(endpoint(GLM), "fake-" + GLM, "{}", false);
        throw new AssertionError("cancelled request was sent");
      } catch (InterruptedIOException expected) {
        check(cancelling.cancelled() && last.body.size() == 0);
      } finally {
        cancelling = null;
      }
    }
    redirect = true;
    int before = calls;
    try {
      net.request(endpoint(GPT), "test", "{}", false);
      throw new AssertionError("redirect");
    } catch (Problem expected) {
      check(calls == before + 1);
    }
    System.out.println(
        "PASS local loopback login, PKCE, state, signed nonce, refresh, cancellation, redirect, SSE"
            + " terminal, GLM and DeepSeek");
  }
}
