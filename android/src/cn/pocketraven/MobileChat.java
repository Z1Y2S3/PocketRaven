package cn.pocketraven;

import static cn.pocketraven.MobileModel.*;

import android.app.AlertDialog;
import android.content.*;
import android.net.Uri;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.*;
import android.widget.*;
import java.net.*;
import java.security.GeneralSecurityException;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** Direct inference is independent of pairing. A completed phone turn only syncs as a receipt. */
final class MobileChat {
  final RavenScreen owner;
  final SharedPreferences prefs;
  final PhoneVault vault;
  final MobileModel net = new MobileModel();
  ChatGptSession oauth;
  final ExecutorService worker = Executors.newSingleThreadExecutor();
  final Map<String, MobileModel> pending = new HashMap<>();
  boolean configuring;
  volatile boolean closed;
  AlertDialog progress;

  MobileChat(RavenScreen owner) {
    this.owner = owner;
    prefs = owner.getSharedPreferences("mobile_models", Context.MODE_PRIVATE);
    vault = new PhoneVault(prefs);
  }

  String provider() {
    return prefs.getString("provider", "");
  }

  boolean direct() {
    return !provider().isEmpty();
  }

  String label() {
    return direct() ? provider() + " · 直连" : owner.peer == null ? "选择对话模型" : "配对电脑";
  }

  boolean canAsk() {
    if (configuring || pending.size() >= 3 || closed) {
      owner.tip(configuring ? "请先完成模型配置" : "请等本轮回答完成再提问");
      return false;
    }
    return true;
  }

  static String failure(Exception e) {
    if (e instanceof Problem) return e.getMessage();
    if (e instanceof SocketTimeoutException) return "请求超时，未自动重发。";
    if (e instanceof GeneralSecurityException) return "凭证校验失败，请重新授权。";
    if (e instanceof JSONException) return "服务响应不完整，请检查模型或重新授权。";
    return "连接失败，请检查网络和模型设置。未自动重发。";
  }

  JSONObject chatSession(String id) throws Exception {
    JSONObject profiles = vault.read(GPT);
    JSONObject old = profiles.optJSONObject(id);
    if (old == null || !old.has("access_token")) throw new Problem("请重新授权 ChatGPT 账号。");
    JSONObject session;
    try {
      session = ChatGptSession.renew(net, old);
    } catch (InvalidGrant e) {
      vault.save(GPT, profiles.put(id, identity(old)));
      throw e;
    }
    if (session != old) vault.save(GPT, profiles.put(id, session));
    if (!session.has("access_token")) throw new Problem("当前账号未授予 ChatGPT 计划用量权限。");
    return session;
  }

  static JSONObject identity(JSONObject session) throws Exception {
    return new JSONObject()
        .put("client_id", session.getString("client_id"))
        .put("sub", session.getString("sub"))
        .put("email", session.optString("email"));
  }

  String apiSecret(String p, String input) throws Problem {
    if (!input.isEmpty()) return apiKey(input);
    try {
      return apiKey(vault.read(p).getString("access_token"));
    } catch (Exception e) {
      throw new Problem("无法读取已保存的密钥，请重新填写 API Key。");
    }
  }

  void ask(JSONObject turn) {
    String p = provider(), model = prefs.getString("model." + p, "");
    boolean context = prefs.getBoolean("history." + p, false),
        search = prefs.getBoolean("search." + p, false);
    String account = prefs.getString("account", "");
    String id = turn.optString("id");
    MobileModel client = new MobileModel();
    pending.put(id, client);
    worker.execute(
        () -> {
          try (Journal db = new Journal(owner.getApplicationContext())) {
            String answer;
            boolean success = false;
            try {
              if (closed || client.cancelled()) throw new InterruptedException();
              List<JSONObject> history = context ? db.mobileHistory(turn) : Collections.emptyList();
              JSONObject payload = payload(p, model, turn.getString("text"), history, search);
              String token =
                  GPT.equals(p) ? chatSession(account).getString("access_token") : apiSecret(p, "");
              String response = client.request(endpoint(p), token, payload.toString(), false);
              answer = answer(p, response);
              success = true;
            } catch (Exception e) {
              answer = closed ? "回答已中断，未自动重发。" : failure(e);
            }
            boolean cancelled = client.cancelled();
            db.finishMobile(id, cancelled ? "已停止等待，未自动重发。" : answer, success && !cancelled);
          } catch (Exception e) {
            owner.ui(() -> owner.tip("手机回答未保存，请检查可用空间"));
          } finally {
            owner.ui(
                () -> {
                  pending.remove(id);
                  owner.refresh();
                  owner.sync();
                });
          }
        });
  }

  void cancel(String id) {
    MobileModel client = pending.get(id);
    if (client == null || client.cancelled()) return;
    if (owner.turn.current(id)) owner.turn.cancelVoice();
    client.close();
    owner.reads.execute(
        () -> {
          try {
            owner.db.finishMobile(id, "已停止等待，未自动重发。", false);
            owner.ui(owner::refresh);
          } catch (Exception e) {
            owner.ui(() -> owner.tip("未能更新状态，请检查可用空间"));
          }
        });
  }

  interface Task {
    Runnable run() throws Exception;
  }

  void configure(String title, Task task) {
    configure(title, task, null);
  }

  void configure(String title, Task task, ChatGptSession attempt) {
    if (configuring || !pending.isEmpty() || closed) {
      owner.tip("请等当前请求完成");
      return;
    }
    configuring = true;
    AlertDialog.Builder builder =
        new AlertDialog.Builder(owner).setMessage(title).setCancelable(false);
    if (attempt != null) builder.setNegativeButton("取消登录", (d, w) -> attempt.close());
    progress = builder.show();
    worker.execute(
        () -> {
          Runnable next;
          try {
            next = task.run();
          } catch (Exception e) {
            String message = failure(e);
            next = () -> owner.tip(message);
          }
          Runnable result = next;
          owner.ui(
              () -> {
                configuring = false;
                if (progress != null) progress.dismiss();
                progress = null;
                owner.updateModelLabel();
                if (attempt == null || !attempt.cancelled()) result.run();
              });
        });
  }

  void settings() {
    if (configuring || !pending.isEmpty()) {
      owner.tip("请等当前请求完成");
      return;
    }
    String[] modes = {"本机检索 / 配对电脑", "ChatGPT 计划（预览）", "智谱 GLM", "DeepSeek"};
    new AlertDialog.Builder(owner)
        .setTitle("对话模型")
        .setItems(
            modes,
            (d, n) -> {
              if (n == 0) {
                prefs.edit().remove("provider").apply();
                owner.updateModelLabel();
                owner.tip("只用本机检索，配对后由电脑回答");
              } else if (n == 1) chatOptions();
              else modelOptions(n == 2 ? GLM : DEEP, null, "");
            })
        .setNegativeButton("取消", null)
        .show();
  }

  void chatOptions() {
    configure(
        "正在读取本机账号",
        () -> {
          JSONObject profiles = vault.read(GPT);
          List<String> ids = new ArrayList<>(), labels = new ArrayList<>();
          Iterator<String> it = profiles.keys();
          while (it.hasNext()) {
            String id = it.next();
            JSONObject account = profiles.getJSONObject(id);
            ids.add(id);
            labels.add(
                (GPT.equals(provider()) && id.equals(prefs.getString("account", "")) ? "当前 · " : "")
                    + account.optString("email")
                    + " · "
                    + id.substring(Math.max(0, id.length() - 6))
                    + (account.has("access_token") ? "" : " · 已退出"));
          }
          labels.add("Continue with ChatGPT");
          return () ->
              new AlertDialog.Builder(owner)
                  .setTitle("ChatGPT 计划")
                  .setItems(
                      labels.toArray(new String[0]),
                      (d, i) -> {
                        if (i == ids.size()) {
                          login("");
                          return;
                        }
                        String id = ids.get(i);
                        boolean signed = profiles.optJSONObject(id).has("access_token");
                        String[] options =
                            signed
                                ? new String[] {"选择账号可用模型", "重新授权", "退出登录"}
                                : new String[] {"重新授权", "移除此注册记录"};
                        new AlertDialog.Builder(owner)
                            .setTitle(labels.get(i))
                            .setItems(
                                options,
                                (dialog, n) -> {
                                  if (n == options.length - 1) {
                                    remove(GPT, id);
                                    return;
                                  }
                                  if (signed && n == 0)
                                    configure("正在获取可用模型", () -> catalog(chatSession(id)));
                                  else login(id);
                                })
                            .setNegativeButton("取消", null)
                            .show();
                      })
                  .setNegativeButton("取消", null)
                  .show();
        });
  }

  void login(String id) {
    new AlertDialog.Builder(owner)
        .setTitle("使用 ChatGPT 计划")
        .setMessage("在系统浏览器授权本机客户端。使用资格和额度取决于账号与工作区。授权后请返回选择模型。不会读取电脑上的 Codex 登录信息。")
        .setPositiveButton("Continue with ChatGPT", (d, w) -> startLogin(id))
        .setNegativeButton("取消", null)
        .show();
  }

  void startLogin(String id) {
    ChatGptSession attempt = oauth = new ChatGptSession();
    configure(
        "等待浏览器授权",
        () -> {
          String host = prefs.getString("host", null);
          if (host == null) {
            host = "urn:uuid:" + UUID.randomUUID();
            if (!prefs.edit().putString("host", host).commit()) throw new Problem("无法保存本机标识。");
          }
          JSONObject profiles = vault.read(GPT);
          JSONObject saved = id.isEmpty() ? new JSONObject() : profiles.getJSONObject(id);
          JSONObject session =
              attempt.login(
                  net,
                  saved,
                  host,
                  url ->
                      owner.ui(
                          () -> {
                            if (progress == null || closed || attempt.cancelled()) return;
                            try {
                              owner.startActivity(
                                  new Intent(Intent.ACTION_VIEW, Uri.parse(url))
                                      .addCategory(Intent.CATEGORY_BROWSABLE));
                            } catch (ActivityNotFoundException e) {
                              attempt.close();
                              owner.tip("请安装系统浏览器");
                            }
                          }));
          if (attempt.cancelled() || closed) throw new InterruptedException();
          String client = session.getString("client_id");
          if (profiles.has(client)
              && !session.getString("sub").equals(profiles.getJSONObject(client).getString("sub")))
            throw new GeneralSecurityException();
          vault.save(GPT, profiles.put(client, session));
          if (!session.has("access_token")) throw new Problem("账号已验证，但没有授予 ChatGPT 计划用量权限。");
          return () -> {
            Runnable choose = () -> configure("正在获取可用模型", () -> catalog(chatSession(client)));
            if (prefs.getBoolean("welcomed", false)) choose.run();
            else
              new AlertDialog.Builder(owner)
                  .setTitle("已授权 ChatGPT 计划")
                  .setMessage("使用此账号的请求将消耗 ChatGPT 计划额度，可在 ChatGPT 设置中管理用量。")
                  .setPositiveButton(
                      "选择模型",
                      (d, w) -> {
                        prefs.edit().putBoolean("welcomed", true).apply();
                        choose.run();
                      })
                  .show();
          };
        },
        attempt);
  }

  Runnable catalog(JSONObject session) throws Exception {
    JSONArray items =
        new JSONObject(
                net.request(OPENAI + "/models", session.getString("access_token"), null, false))
            .getJSONArray("models");
    LinkedHashMap<String, String> models = new LinkedHashMap<>();
    for (int i = 0; i < items.length(); i++) {
      JSONObject item = items.getJSONObject(i);
      String slug = item.optString("slug");
      if ("list".equals(item.optString("visibility")) && validModelId(slug))
        models.put(slug, item.optString("display_name", slug));
    }
    if (models.isEmpty()) throw new Problem("这个账号暂未返回可用模型。");
    return () -> modelOptions(GPT, models, session.optString("client_id"));
  }

  EditText field(String hint) {
    EditText t = new EditText(owner);
    t.setSingleLine();
    t.setHint(hint);
    t.setSaveEnabled(false);
    return t;
  }

  static TextWatcher resetHistoryOnEdit(Runnable reset) {
    return new TextWatcher() {
      public void beforeTextChanged(CharSequence s, int start, int count, int after) {}

      public void onTextChanged(CharSequence s, int start, int before, int count) {
        reset.run();
      }

      public void afterTextChanged(Editable s) {}
    };
  }

  void modelOptions(String p, LinkedHashMap<String, String> models, String account) {
    boolean gpt = GPT.equals(p);
    LinearLayout form = owner.line(false);
    int pad = owner.px(20);
    form.setPadding(pad, 0, pad, 0);
    EditText key = field(vault.has(p) ? "已保存密钥，留空沿用" : "API Key");
    key.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
    key.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
    key.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
    EditText model = field("模型 ID");
    Button test = new Button(owner);
    Spinner picker = new Spinner(owner);
    List<String> ids = new ArrayList<>();
    if (gpt) {
      ids.addAll(models.keySet());
      picker.setAdapter(
          new ArrayAdapter<>(
              owner,
              android.R.layout.simple_spinner_dropdown_item,
              new ArrayList<>(models.values())));
      picker.setSelection(Math.max(0, ids.indexOf(prefs.getString("model." + p, ""))));
      form.addView(picker);
    } else {
      model.setText(prefs.getString("model." + p, defaultModel(p)));
      form.addView(model);
      form.addView(key);
      test.setText("测试连接");
      form.addView(test);
      TextView info = new TextView(owner);
      info.setText("测试仅发送「请只回复好」，可能消耗额度，不保存问答。");
      form.addView(info);
    }
    CheckBox history = new CheckBox(owner), search = new CheckBox(owner);
    history.setText("附带同会话、同场景最近 4 轮问答");
    history.setChecked(
        (!gpt || account.equals(prefs.getString("account", "")))
            && prefs.getBoolean("history." + p, false));
    if (!gpt && vault.has(p))
      key.addTextChangedListener(resetHistoryOnEdit(() -> history.setChecked(false)));
    form.addView(history);
    if (gpt) {
      search.setText("允许按需联网搜索");
      search.setChecked(
          account.equals(prefs.getString("account", "")) && prefs.getBoolean("search." + p, false));
      form.addView(search);
    }
    ScrollView scroll = new ScrollView(owner);
    scroll.addView(form);
    AlertDialog.Builder builder =
        new AlertDialog.Builder(owner)
            .setTitle(p + " · 手机直连")
            .setMessage("问题文字将发给 " + p + "，可能消耗额度。录音和密钥不会同步到电脑。配对后会同步问答。")
            .setView(scroll)
            .setNegativeButton("取消", null)
            .setPositiveButton("启用", null);
    if (!gpt && vault.has(p)) builder.setNeutralButton("删除密钥", (d, w) -> remove(p, ""));
    AlertDialog dialog = builder.create();
    dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
    dialog.show();
    dialog.setOnDismissListener(d -> key.setText(""));
    View.OnClickListener submit =
        v -> {
          if (configuring || !dialog.isShowing()) return;
          boolean testing = v == test;
          String id =
              gpt ? ids.get(picker.getSelectedItemPosition()) : model.getText().toString().trim();
          String secret = key.getText().toString().trim();
          if (!validModelId(id)) {
            model.setError("请检查模型 ID");
            return;
          }
          if (!gpt && secret.isEmpty() && !vault.has(p)) {
            key.setError("请填写有效密钥");
            return;
          }
          boolean remember = history.isChecked(), web = gpt && search.isChecked();
          configure(
              testing ? "正在测试 " + p : "正在保存",
              () -> {
                String token = gpt ? "" : apiSecret(p, secret);
                if (testing) {
                  net.testConnection(p, id, token);
                  return () -> owner.tip("测试通过，点击“启用”保存");
                }
                SharedPreferences.Editor edit = prefs.edit();
                if (!gpt && !secret.isEmpty())
                  vault.stage(edit, p, new JSONObject().put("access_token", token));
                if (!edit.putString("provider", p)
                    .putString("account", account)
                    .putString("model." + p, id)
                    .putBoolean("history." + p, remember)
                    .putBoolean("search." + p, web)
                    .commit()) throw new Problem("未能保存配置，请检查空间。");
                return () -> {
                  dialog.dismiss();
                  owner.tip("已保存 · " + id);
                };
              });
        };
    if (!gpt) test.setOnClickListener(submit);
    dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(submit);
  }

  void remove(String p, String account) {
    new AlertDialog.Builder(owner)
        .setTitle("移除 " + p + " 凭证？")
        .setMessage("手机上的历史问答将保留。")
        .setNegativeButton("取消", null)
        .setPositiveButton(
            "移除",
            (d, w) ->
                configure(
                    "正在移除",
                    () -> {
                      boolean revoked = true;
                      if (GPT.equals(p)) {
                        JSONObject profiles = vault.read(GPT);
                        JSONObject session = profiles.getJSONObject(account);
                        if (!session.has("access_token")) profiles.remove(account);
                        else {
                          revoked = false;
                          if (session.has("refresh_token")) {
                            try {
                              net.request(
                                  ChatGptSession.AUTH + "oauth/revoke",
                                  null,
                                  ChatGptSession.form(
                                      "client_id",
                                      session.getString("client_id"),
                                      "token",
                                      session.getString("refresh_token"),
                                      "token_type_hint",
                                      "refresh_token"),
                                  true);
                              revoked = true;
                            } catch (Exception ignored) {
                            }
                          }
                          profiles.put(account, identity(session));
                        }
                        vault.save(GPT, profiles);
                      } else vault.clear(p);
                      if (!GPT.equals(p) || account.equals(prefs.getString("account", ""))) {
                        SharedPreferences.Editor edit =
                            prefs
                                .edit()
                                .remove("model." + p)
                                .remove("history." + p)
                                .remove("search." + p);
                        if (provider().equals(p)) edit.remove("provider").remove("account");
                        if (!edit.commit()) throw new Problem("配置未清除，请重新检查。");
                      }
                      String note = revoked ? "已移除凭证" : "已清除本机凭证。远端撤销未确认，请在 ChatGPT 设置中断开授权。";
                      return () -> owner.tip(note);
                    }))
        .show();
  }

  void close() {
    closed = true;
    if (progress != null) progress.dismiss();
    if (oauth != null) oauth.close();
    for (MobileModel client : pending.values()) client.close();
    net.close();
    worker.shutdown();
  }
}
