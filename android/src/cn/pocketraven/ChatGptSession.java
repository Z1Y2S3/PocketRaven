package cn.pocketraven;

import static cn.pocketraven.MobileModel.*;
import static java.nio.charset.StandardCharsets.UTF_8;

import java.io.*;
import java.math.BigInteger;
import java.net.*;
import java.security.*;
import java.security.spec.RSAPublicKeySpec;
import java.util.*;
import java.util.function.Consumer;
import org.json.*;

/** Local ChatGPT plan client. Never reads Codex auth files or handles passwords. */
final class ChatGptSession {
  static final String ISSUER = "https://auth.openai.com";
  static final String AUTH = ISSUER + "/api/accounts/";
  static final String GRANT = "chatgpt.tokens.use.direct";
  static final String REGISTER = "dynamic_agent_client";
  private static final SecureRandom RANDOM = new SecureRandom();
  private static final Base64.Decoder DECODER = Base64.getUrlDecoder();
  private volatile ServerSocket server;
  private volatile boolean closed;

  boolean cancelled() {
    return closed;
  }

  static String encode(byte[] data) {
    return Base64.getUrlEncoder().withoutPadding().encodeToString(data);
  }

  static String random() {
    byte[] bytes = new byte[32];
    RANDOM.nextBytes(bytes);
    return encode(bytes);
  }

  static String form(String... fields) throws Exception {
    StringJoiner out = new StringJoiner("&");
    for (int i = 0; i < fields.length; i += 2)
      out.add(fields[i] + "=" + URLEncoder.encode(fields[i + 1], "UTF-8"));
    return out.toString();
  }

  static Map<String, String> callback(String path, String state, String expected) throws Exception {
    if (!path.startsWith("/auth/callback?") || path.contains("#")) throw new Problem("授权回调无效。");
    Map<String, String> values = new HashMap<>();
    for (String pair : path.substring(path.indexOf('?') + 1).split("&")) {
      String[] kv = pair.split("=", 2);
      if (kv.length != 2
          || values.put(URLDecoder.decode(kv[0], "UTF-8"), URLDecoder.decode(kv[1], "UTF-8"))
              != null) throw new Problem("重复或缺失授权字段。");
    }
    if (!state.equals(values.get("state"))) throw new Problem("授权状态校验失败。");
    if (values.containsKey("error")) throw new Problem("未获得 ChatGPT 授权。");
    String client = values.getOrDefault("client_id", expected);
    if (client.isEmpty()
        || client.equals(REGISTER)
        || (!expected.isEmpty() && !expected.equals(client))
        || values.getOrDefault("code", "").isEmpty()) throw new Problem("授权未完成，请重新登录。");
    values.put("client_id", client);
    return values;
  }

  static JSONObject verified(String jwt, String nonce, String client, JSONArray keys, long now)
      throws Exception {
    String[] parts = jwt.split("\\.", -1);
    if (parts.length != 3) throw new GeneralSecurityException();
    JSONObject header = new JSONObject(new String(DECODER.decode(parts[0]), UTF_8));
    if (!"RS256".equals(header.getString("alg")) || header.has("crit"))
      throw new GeneralSecurityException();
    for (int i = 0; i < keys.length(); i++) {
      JSONObject key = keys.getJSONObject(i);
      if (!header.getString("kid").equals(key.getString("kid"))
          || !"RSA".equals(key.optString("kty"))
          || !"sig".equals(key.optString("use", "sig"))
          || !"RS256".equals(key.optString("alg", "RS256"))) continue;
      BigInteger n = new BigInteger(1, DECODER.decode(key.getString("n")));
      BigInteger e = new BigInteger(1, DECODER.decode(key.getString("e")));
      if (n.bitLength() < 2048) throw new GeneralSecurityException();
      Signature sig = Signature.getInstance("SHA256withRSA");
      sig.initVerify(KeyFactory.getInstance("RSA").generatePublic(new RSAPublicKeySpec(n, e)));
      sig.update((parts[0] + "." + parts[1]).getBytes(UTF_8));
      if (!sig.verify(DECODER.decode(parts[2]))) throw new GeneralSecurityException();
      JSONObject claims = new JSONObject(new String(DECODER.decode(parts[1]), UTF_8));
      JSONArray aud = claims.optJSONArray("aud");
      boolean match =
          aud == null
              ? client.equals(claims.get("aud"))
              : aud.length() == 1 && client.equals(aud.get(0));
      if (!match
          || !client.equals(claims.optString("azp", client))
          || !ISSUER.equals(claims.get("iss"))
          || claims.getLong("exp") <= now
          || claims.optLong("nbf", 0) > now + 60
          || claims.getLong("iat") > now + 60
          || claims.isNull("sub")
          || claims.getString("sub").isEmpty()
          || (nonce != null && !nonce.equals(claims.get("nonce"))))
        throw new GeneralSecurityException();
      return claims;
    }
    throw new GeneralSecurityException();
  }

  private static long now() {
    return System.currentTimeMillis() / 1000;
  }

  static JSONObject session(
      MobileModel net, JSONObject previous, String client, String nonce, String body)
      throws Exception {
    JSONObject result = new JSONObject(net.request(AUTH + "oauth/token", null, body, true));
    boolean refresh = nonce == null;
    String scope = result.optString("scope", refresh ? previous.optString("scope") : "");

    if (!"bearer".equalsIgnoreCase(result.optString("token_type"))
        || result.getLong("expires_in") <= 0
        || result.isNull("access_token")
        || result.getString("access_token").isEmpty()) throw new GeneralSecurityException();
    String id = previous.optString("sub"), email = previous.optString("email");
    if (!refresh || result.has("id_token")) {
      JSONArray keys =
          new JSONObject(net.request(ISSUER + "/.well-known/jwks.json", null, null, false))
              .getJSONArray("keys");
      JSONObject verified = verified(result.getString("id_token"), nonce, client, keys, now());
      if (!id.isEmpty() && !id.equals(verified.getString("sub")))
        throw new Problem("账号不一致，已保留原账号。");
      id = verified.getString("sub");
      email = verified.optString("email", email);
    }
    if (id.isEmpty()) throw new GeneralSecurityException();
    JSONObject value = new JSONObject().put("client_id", client).put("sub", id).put("email", email);
    Set<String> grants = new HashSet<>(Arrays.asList(scope.split("\\s+")));
    if (!grants.contains(GRANT) || !grants.contains("resource.invoke")) return value;
    value
        .put("scope", scope)
        .put("access_token", result.getString("access_token"))
        .put("expires", now() + result.getLong("expires_in"));
    for (String field : new String[] {"id_token", "refresh_token"}) {
      String s = result.optString(field, refresh ? previous.optString(field) : "");
      if (!s.isEmpty()) value.put(field, s);
    }
    return value;
  }

  static JSONObject renew(MobileModel net, JSONObject saved) throws Exception {
    if (saved.optLong("expires") > now() + 90) return saved;
    if (!saved.has("refresh_token")) throw new Problem("ChatGPT 登录已失效，请重新授权。");
    String client = saved.getString("client_id");
    return session(
        net,
        saved,
        client,
        null,
        form(
            "grant_type",
            "refresh_token",
            "client_id",
            client,
            "refresh_token",
            saved.getString("refresh_token"),
            "resource",
            OPENAI));
  }

  void cancel() {
    ServerSocket socket = server;
    if (socket != null)
      try {
        socket.close();
      } catch (IOException ignored) {
      }
  }

  void close() {
    closed = true;
    cancel();
  }

  JSONObject login(MobileModel net, JSONObject saved, String host, Consumer<String> open)
      throws Exception {
    String state = random(),
        nonce = random(),
        verifier = random(),
        client = saved.optString("client_id");
    String challenge =
        encode(MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(UTF_8)));
    try (ServerSocket listener = new ServerSocket(0, 2, InetAddress.getByName("127.0.0.1"))) {
      server = listener;
      if (closed) throw new InterruptedIOException();
      String origin = "127.0.0.1:" + listener.getLocalPort();
      String redirect = "http://" + origin + "/auth/callback";
      String query =
          form(
              "response_type",
              "code",
              "client_id",
              client.isEmpty() ? REGISTER : client,
              "ext_agent_host_id",
              host,
              "redirect_uri",
              redirect,
              "scope",
              "openid profile email offline_access resource.invoke " + GRANT,
              "resource",
              OPENAI,
              "state",
              state,
              "nonce",
              nonce,
              "code_challenge_method",
              "S256",
              "code_challenge",
              challenge);
      if (client.isEmpty()) query += "&" + form("agent_name_hint", "口袋渡鸦");
      open.accept(AUTH + "authorize?" + query);
      listener.setSoTimeout(180000);
      Map<String, String> params;
      try (Socket socket = listener.accept()) {
        socket.setSoTimeout(4000);
        InputStream in = socket.getInputStream();
        StringBuilder header = new StringBuilder();
        while (header.length() < 16384) {
          int b = in.read();
          if (b < 0) break;
          header.append((char) b);
          if (b == 10
              && header.length() >= 4
              && header.substring(header.length() - 4).equals("\r\n\r\n")) break;
        }
        String[] request = header.toString().split("\r\n", 2)[0].split(" ");
        if (request.length != 3
            || !"GET".equals(request[0])
            || !header.toString().toLowerCase(Locale.ROOT).contains("\r\nhost: " + origin + "\r\n"))
          throw new Problem("登录回调无效。");
        params = callback(request[1], state, client);
        socket
            .getOutputStream()
            .write(
                ("HTTP/1.1 200 OK\r\n"
                     + "Content-Type: text/plain; charset=UTF-8\r\n"
                     + "Cache-Control: no-store\r\n"
                     + "Referrer-Policy: no-referrer\r\n"
                     + "Connection: close\r\n\r\n"
                     + "请返回口袋渡鸦完成验证和模型选择。")
                    .getBytes(UTF_8));
      }
      if (closed) throw new InterruptedIOException();
      client = params.get("client_id");
      return session(
          net,
          saved,
          client,
          nonce,
          form(
              "grant_type",
              "authorization_code",
              "client_id",
              client,
              "code",
              params.get("code"),
              "code_verifier",
              verifier,
              "redirect_uri",
              redirect,
              "resource",
              OPENAI));
    } finally {
      server = null;
    }
  }
}
