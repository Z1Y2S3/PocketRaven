package cn.pocketraven;

import static cn.pocketraven.ChatGptSession.*;
import static cn.pocketraven.MobileModel.*;
import static java.nio.charset.StandardCharsets.UTF_8;

import java.net.*;
import java.security.*;
import java.security.interfaces.RSAPublicKey;
import java.util.*;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import org.json.*;

public final class CheckMobile {
  interface Probe {
    void run() throws Exception;
  }

  static int assertions;

  static void expect(boolean ok) {
    if (!ok) throw new AssertionError();
    assertions++;
  }

  static void denied(Probe probe) throws Exception {
    try {
      probe.run();
      throw new AssertionError("unexpected success");
    } catch (Problem | GeneralSecurityException | JSONException expected) {
      assertions++;
    }
  }

  static String token(KeyPair pair, JSONObject claims) throws Exception {
    String input =
        encode("{\"alg\":\"RS256\",\"kid\":\"test\"}".getBytes(UTF_8))
            + "."
            + encode(claims.toString().getBytes(UTF_8));
    Signature s = Signature.getInstance("SHA256withRSA");
    s.initSign(pair.getPrivate());
    s.update(input.getBytes(UTF_8));
    return input + "." + encode(s.sign());
  }

  static void authentication() throws Exception {
    String path = "/auth/callback?code=sample&state=state&client_id=client";
    expect(callback(path, "state", "").get("code").equals("sample"));
    expect(
        callback("/auth/callback?code=sample&state=state", "state", "known")
            .get("client_id")
            .equals("known"));
    denied(() -> callback(path, "wrong", ""));
    denied(() -> callback(path, "state", "another"));
    denied(() -> callback(path + "&state=state", "state", ""));
    denied(() -> callback(path + "&error=access_denied", "state", ""));
    denied(() -> callback(path.replace("client_id", "bad"), "state", ""));
    denied(() -> callback(path.replace("=client", "=" + REGISTER), "state", ""));
    denied(() -> callback(path.replace("/auth/", "/other/"), "state", ""));
    KeyPairGenerator gen = KeyPairGenerator.getInstance("RSA");
    gen.initialize(2048);
    KeyPair pair = gen.generateKeyPair();
    RSAPublicKey pub = (RSAPublicKey) pair.getPublic();
    JSONArray keys =
        new JSONArray()
            .put(
                new JSONObject()
                    .put("kid", "test")
                    .put("kty", "RSA")
                    .put("n", encode(pub.getModulus().toByteArray()))
                    .put("e", encode(pub.getPublicExponent().toByteArray())));
    JSONObject claims =
        new JSONObject()
            .put("aud", "client")
            .put("iss", ISSUER)
            .put("nonce", "once")
            .put("sub", "123")
            .put("exp", 1700)
            .put("iat", 900);
    String jwt = token(pair, claims);
    expect(verified(jwt, "once", "client", keys, 1000).getString("sub").equals("123"));
    denied(() -> verified(jwt, "wrong", "client", keys, 1000));
    denied(() -> verified(jwt, "once", "wrong", keys, 1000));
    denied(() -> verified(jwt, "once", "client", keys, 1700));
    denied(() -> verified(token(gen.generateKeyPair(), claims), "once", "client", keys, 1000));
    denied(
        () ->
            verified(
                token(pair, claims.put("iss", "https://example.invalid")),
                "once",
                "client",
                keys,
                1000));
    denied(() -> verified(jwt, "once", "client", new JSONArray(), 1000));
    KeyGenerator aes = KeyGenerator.getInstance("AES");
    aes.init(256);
    SecretKey key = aes.generateKey();
    String sealed = PhoneVault.seal(GLM, key, "secret");
    expect(!sealed.contains("secret"));
    expect(!sealed.equals(PhoneVault.seal(GLM, key, "secret")));
    expect(PhoneVault.unseal(GLM, key, sealed).equals("secret"));
    denied(() -> PhoneVault.unseal(DEEP, key, sealed));
    denied(() -> PhoneVault.unseal(GLM, aes.generateKey(), sealed));
    expect(form("code", "a&b=c+d").equals("code=a%26b%3Dc%2Bd"));
  }

  static void quickReplies() {
    for (String text : new String[] {"你 好！", "渡鸦，您好。", "你好呀", "嗨", "哈喽"})
      expect(ReplyTurn.instantReply("turn", text).equals("你好，我在。"));
    for (String text : new String[] {"在吗", "你在吗？", "在不在", "口袋渡鸦,你在不在?"})
      expect(ReplyTurn.instantReply("turn", text).equals("我在。"));
    for (String text : new String[] {"渡鸦，你是谁？", "你是谁呀", "你叫什么", "你叫什么名字"})
      expect(ReplyTurn.instantReply("turn", text).equals("我是口袋渡鸦，你的个人语音助手。"));
    for (String text : new String[] {"你好，今天天气怎样", "你是谁的助手", "他问你是谁", "你好，帮我查路线", "记一下你好"})
      expect(ReplyTurn.instantReply("turn", text).isEmpty());
    expect(ReplyTurn.instantReply("note", "你好").isEmpty());
    ReplyTurn turn = new ReplyTurn();
    turn.sent("voice", true, 1);
    expect(turn.finish("voice", 1));
    expect(!turn.finish("voice", 2));
    turn.sent("typed", false, 3);
    expect(!turn.finish("typed", 3));
    int retry = 0;
    for (int delay : new int[] {3000, 6000, 12000, 15000, 15000}) {
      retry = RavenScreen.nextOfflineRetry(retry);
      expect(retry == delay);
    }
  }

  static void providerSettings() throws Exception {
    boolean[] attached = {true};
    android.text.TextWatcher reset = MobileChat.resetHistoryOnEdit(() -> attached[0] = false);
    expect(attached[0]);
    reset.onTextChanged("new", 0, 0, 3);
    expect(!attached[0]);
    attached[0] = true;
    reset.onTextChanged("new2", 3, 0, 1);
    expect(!attached[0]);
    expect(defaultModel(GLM).equals("glm-4.7-flash"));
    expect(defaultModel(DEEP).equals("deepseek-flash"));
    expect(apiKey("  bEaReR  sk-test-value  ").equals("sk-test-value"));
    expect(apiKey("test-key.mock").equals("test-key.mock"));
    for (String invalid :
        new String[] {"", "Bearer ", "short", "Bearer token with spaces", "token\nvalue"})
      denied(() -> apiKey(invalid));
    for (String p : new String[] {GLM, DEEP}) {
      JSONObject test = probe(p, defaultModel(p));
      expect(test.length() == 5 && !test.getBoolean("stream") && test.getInt("max_tokens") == 64);
      expect(test.getString("model").equals(defaultModel(p)));
      expect(test.getJSONObject("thinking").getString("type").equals("disabled"));
      JSONArray lines = test.getJSONArray("messages");
      expect(lines.length() == 1 && lines.getJSONObject(0).getString("role").equals("user"));
      expect(lines.getJSONObject(0).getString("content").equals("请只回复好"));
      expect(!probe(p, "custom.model").has("thinking"));
      denied(() -> probe(p, "invalid id"));
      String message =
          "{\"choices\":[{\"message\":{\"content\":\"好\"},\"finish_reason\":\"stop\"}]}";
      expect(answer(p, message).equals("好"));
      denied(() -> answer(p, message.replace(",\"finish_reason\":\"stop\"", "")));
      denied(() -> answer(p, message.replace("stop", "content_filter")));
      denied(() -> answer(p, message.replace("stop", "sensitive")));
      denied(() -> answer(p, message.replace("好", "  ")));
      denied(() -> answer(p, message.replace("stop", "tool_calls")));
      try {
        answer(p, message.replace("stop", "length"));
        throw new AssertionError("truncated probe accepted");
      } catch (Problem expected) {
        expect(!expected.getMessage().contains("缩短问题"));
      }
    }
    denied(() -> probe(GPT, "gpt"));
    expect(!error(402).equals(error(429)));
    expect(!error(401).equals(error(403)));
    expect(error(429, new JSONObject().put("code", "1315")).contains("密钥"));
    for (int code : new int[] {1001, 1113, 1211, 1220, 1261, 1301, 1302, 1305, 1308, 1315}) {
      JSONObject detail =
          new JSONObject().put("message", "unsafe").put("code", Integer.toString(code));
      String failure = error(400, detail);
      expect(!failure.contains("unsafe") && !failure.equals(error(400)));
      try {
        answer(GLM, new JSONObject().put("error", detail).toString());
        throw new AssertionError("provider error accepted");
      } catch (Problem expected) {
        expect(expected.getMessage().equals(failure));
      }
    }
    expect(error(401, new JSONObject().put("code", "unknown")).equals(error(401)));
  }

  public static void main(String[] args) throws Exception {
    quickReplies();
    providerSettings();
    authentication();
    MobileModel cancelled = new MobileModel();
    expect(!cancelled.cancelled());
    cancelled.close();
    expect(cancelled.cancelled());
    expect(endpoint(GLM).equals("https://open.bigmodel.cn/api/paas/v4/chat/completions"));
    expect(endpoint(DEEP).equals("https://api.deepseek.com/chat/completions"));
    expect(endpoint(GPT).equals("https://api.openai.com/v1/responses"));
    denied(() -> endpoint("http://anything"));
    List<JSONObject> history = new ArrayList<>();
    for (int i = 0; i < 6; i++)
      history.add(new JSONObject().put("text", "问题" + i).put("answer", "回答" + i));
    for (String p : new String[] {DEEP, GLM}) {
      JSONObject raw = payload(p, "demo", "你好", history, false);
      JSONArray m = raw.getJSONArray("messages");
      expect(
          m.length() == 10 && !raw.has("tools") && !raw.has("input") && !raw.getBoolean("stream"));
      expect(m.getJSONObject(1).getString("content").equals("问题2"));
      expect(m.getJSONObject(9).getString("content").equals("你好"));
      expect(
          payload(p, "demo", "你好", Collections.emptyList(), false).getJSONArray("messages").length()
              == 2);
      String response =
          "{\"choices\":[{\"message\":{\"content\":\"回答\",\"reasoning_content\":\"隐藏\"},\"finish_reason\":\"stop\"}]}";
      expect(answer(p, response).equals("回答"));
      denied(() -> answer(p, response.replace("stop", "length")));
      denied(() -> answer(p, response.replace("回答", "代付")));
      denied(() -> answer(p, response.replace("\"回答\"", "null")));
    }
    JSONObject request = payload(GPT, "demo", "问题", history, true);
    expect(
        !request.has("messages")
            && request.getBoolean("stream")
            && !request.getBoolean("store")
            && request.has("tools"));
    expect(request.getJSONArray("input").length() == 9);
    expect(!payload(GPT, "demo", "问题", history, false).has("tools"));
    String stream =
        "event: response.output_text.delta\n"
            + "data: {\"type\":\"response.output_text.delta\",\"delta\":\"你好\"}\n\n";
    String done =
        "data: {\"type\":\"response.completed\",\"response\":{\"status\":\"completed\"}}\n\n";
    expect(answer(GPT, stream + done).equals("你好"));
    denied(() -> answer(GPT, stream));
    denied(() -> answer(GPT, stream + "data: {\"type\":\"response.failed\"}\n" + done));
    denied(() -> answer(GPT, stream + done.replace(":\"completed\"", ":\"incomplete\"")));
    denied(() -> payload(GPT, "demo", "请帮我支 付", history, true));
    JSONArray output = new JSONArray().put(new JSONObject().put("type", "web_search_call"));
    denied(() -> withCitations(output, "无法核对"));
    JSONObject citation =
        new JSONObject()
            .put("type", "url_citation")
            .put("url", "https://example.org/")
            .put("start_index", 3)
            .put("end_index", 6);
    JSONObject content =
        new JSONObject()
            .put("type", "output_text")
            .put("text", "🌞晴天[1]")
            .put("annotations", new JSONArray().put(citation));
    output.put(
        new JSONObject().put("type", "message").put("content", new JSONArray().put(content)));
    expect(withCitations(output, "").trim().equals("🌞晴天 https://example.org/"));
    citation.put("url", "http://example.org/");
    denied(() -> withCitations(output, ""));
    for (String p : new String[] {GLM, DEEP}) {
      String model = p.equals(GLM) ? "glm-4.5-flash" : "deepseek-flash";
      expect(
          payload(p, model, "你好", history, false)
              .getJSONObject("thinking")
              .getString("type")
              .equals("disabled"));
      expect(!payload(p, "other", "你好", history, false).has("thinking"));
    }
    expect(!error(401).equals(error(429)));
    expect(!blocked("今天我们去哪里吃饭？"));
    System.out.println(
        "PASS "
            + assertions
            + " Android model checks: instant replies, retries, routing, auth, keys, history,"
            + " responses, citations and policy");
  }
}
