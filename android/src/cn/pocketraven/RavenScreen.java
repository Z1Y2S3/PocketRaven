package cn.pocketraven;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.*;
import android.speech.tts.TextToSpeech;
import android.text.SpannableString;
import android.text.method.LinkMovementMethod;
import android.text.style.ClickableSpan;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.regex.Matcher;
import org.json.*;

abstract class RavenScreen extends Activity {
  final ExecutorService io = Executors.newSingleThreadExecutor();
  final ExecutorService reads = Executors.newSingleThreadExecutor();
  final ReplyTurn turn = new ReplyTurn();
  final Handler handler = new Handler(Looper.getMainLooper());
  Journal db;
  MobileChat mobile;
  SharedPreferences prefs;
  LinearLayout feed;
  EditText editor;
  TextView connection, mic, modelButton;
  ScrollView scroller;
  volatile Peer peer;
  volatile boolean active;
  volatile long reload;
  boolean syncing, syncAgain, offline, listening, spoken, follow = true;
  TextToSpeech tts;
  String query = "", room = "main", scene = "日常";
  int accent, ink, bg, soft;

  int px(int n) {
    return (int) (n * getResources().getDisplayMetrics().density);
  }

  LinearLayout line(boolean horizontal) {
    LinearLayout l = new LinearLayout(this);
    l.setOrientation(horizontal ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
    l.setGravity(horizontal ? Gravity.CENTER_VERTICAL : Gravity.START);
    return l;
  }

  GradientDrawable shape(int color, int radius) {
    GradientDrawable d = new GradientDrawable();
    d.setColor(color);
    d.setCornerRadius(px(radius));
    return d;
  }

  TextView label(String s, int size, int color) {
    TextView t = new TextView(this);
    t.setText(s);
    t.setTextSize(size);
    t.setTextColor(color);
    t.setPadding(px(10), px(9), px(10), px(9));
    t.setLineSpacing(3, 1.13f);
    return t;
  }

  TextView button(String title, Runnable fn) {
    TextView b = label(title, 15, accent);
    b.setGravity(Gravity.CENTER);
    b.setMinHeight(px(48));
    b.setOnClickListener(v -> fn.run());
    return b;
  }

  void tip(String text) {
    Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
  }

  void ui(Runnable work) {
    handler.post(
        () -> {
          if (!isDestroyed() && !isFinishing()) work.run();
        });
  }

  String scope() {
    return prefs.getString("scope", "");
  }

  static int voiceIndex(int index, boolean migrated) {
    if (migrated) return index >= 0 && index < 3 ? index : 0;
    return index == 4 ? 2 : index == 1 ? 1 : 0;
  }

  @Override
  public void onCreate(Bundle state) {
    super.onCreate(state);
    prefs = getSharedPreferences("settings", MODE_PRIVATE);
    boolean migrated = prefs.getBoolean("voiceTrio", false);
    int index = prefs.getInt("voice", 0);
    int selected = voiceIndex(index, migrated);
    if (!migrated || selected != index)
      prefs.edit().putInt("voice", selected).putBoolean("voiceTrio", true).apply();
    db = new Journal(this);
    mobile = new MobileChat(this);
    try {
      peer = new Peer(new JSONObject(prefs.getString("peer", "")));
    } catch (Exception ignored) {
    }
    buildScreen(prefs.getString("draft", ""), "本机");
    tts =
        new TextToSpeech(
            this,
            status -> {
              if (status == TextToSpeech.SUCCESS && tts != null) {
                int language = tts.setLanguage(Locale.SIMPLIFIED_CHINESE);
                android.util.Log.i("RavenVoice", "system_chinese=" + (language >= 0));
              } else android.util.Log.i("RavenVoice", "system_chinese=false");
            });
  }

  // Changing colors must not destroy the worker that owns a pending, possibly billed answer.
  void buildScreen(String draft, String connectionText) {
    int n = prefs.getInt("theme", 0);
    accent = new int[] {0xff2458df, 0xff60e8e4, 0xffb3461e, 0xff096454, 0xff7345b4}[n];
    bg = new int[] {0xffffffff, 0xff0a101e, 0xfffffaf4, 0xfff9fcf8, 0xfffcfaff}[n];
    soft = new int[] {0xffedf3ff, 0xff14213a, 0xffffecdb, 0xffe4f3eb, 0xfff1eafd}[n];
    ink = n == 1 ? 0xffecf4ff : 0xff132341;
    LinearLayout root = line(false);
    root.setBackgroundColor(bg);
    root.setOnApplyWindowInsetsListener(
        (v, in) -> {
          v.setPadding(
              px(12),
              in.getSystemWindowInsetTop() + px(8),
              px(12),
              in.getSystemWindowInsetBottom() + px(10));
          return in;
        });
    LinearLayout header = line(true);
    TextView brand = label("口袋渡鸦", 21, ink);
    brand.setTypeface(Typeface.DEFAULT_BOLD);
    header.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
    header.addView(button("检索", this::search));
    header.addView(button("设置", this::options));
    root.addView(header, -1, -2);
    LinearLayout statusLine = line(true);
    connection = label(connectionText, 13, accent);
    statusLine.addView(connection, new LinearLayout.LayoutParams(0, -2, 1));
    modelButton =
        button(
            "",
            () -> {
              stop();
              mobile.settings();
            });
    modelButton.setMaxWidth(px(155));
    modelButton.setSingleLine();
    modelButton.setEllipsize(android.text.TextUtils.TruncateAt.END);
    updateModelLabel();
    statusLine.addView(modelButton);
    root.addView(statusLine, -1, -2);
    scroller = new ScrollView(this);
    scroller.setFillViewport(true);
    feed = line(false);
    scroller.addView(feed);
    root.addView(scroller, new LinearLayout.LayoutParams(-1, 0, 1));
    mic = button("●   开始对话", this::listen);
    mic.setTextColor(bg);
    mic.setBackground(shape(accent, 30));
    mic.setTextSize(18);
    mic.setOnLongClickListener(
        v -> {
          if (!spoken && !listening) startSpeech(true);
          return true;
        });
    root.addView(mic, -1, px(56));
    LinearLayout bottom = line(true);
    editor = new EditText(this);
    editor.setTextColor(ink);
    editor.setHintTextColor(accent);
    editor.setBackground(null);
    editor.setHint("想聊点什么？");
    editor.setMaxLines(4);
    editor.setText(draft);
    editor.setSelection(editor.length());
    bottom.setPadding(px(10), px(6), 0, 0);
    bottom.addView(editor, new LinearLayout.LayoutParams(0, -2, 1));
    bottom.addView(button("速记", () -> save("note", false)));
    bottom.addView(button("发送", () -> save("turn", false)));
    root.addView(bottom, -1, -2);
    setContentView(root);
  }

  void updateModelLabel() {
    modelButton.setText(mobile.label() + " ›");
  }

  static boolean isNote(String text) {
    return text.matches("(?s)^(请)?(帮我)?记(一下|下(?!了|的|吗|没|什么|[?？]|$)|一笔|住).*")
        || (text.startsWith("帮我记") && !text.startsWith("帮我记下") && !text.startsWith("帮我记这节课"));
  }

  void save(String kind, boolean voice) {
    String s = editor.getText().toString().trim();
    if (s.isEmpty() || s.length() > 8000) {
      tip("请输入 1 至 8000 字");
      return;
    }
    if (MobileModel.blocked(s)) {
      tip("受保护规则限制，未执行");
      return;
    }
    if (isNote(s)) kind = "note";
    try {
      String instant = ReplyTurn.instantReply(kind, s);
      boolean direct = instant.isEmpty() && kind.equals("turn") && mobile.direct();
      if (direct && !mobile.canAsk()) return;
      JSONObject m = db.add(kind, s, peer == null ? "" : scope(), room, scene, direct, instant);
      stop();
      editor.setText("");
      prefs.edit().remove("draft").apply();
      query = "";
      follow = true;
      if (kind.equals("turn")) {
        String id = m.getString("id");
        long now = SystemClock.elapsedRealtime();
        turn.sent(id, voice, now);
        if (!instant.isEmpty() && turn.finish(id, now)) speak(instant);
      }
      refresh();
      if (direct) {
        mobile.ask(m);
        return;
      }
      if (voice && "note".equals(kind)) speak("记下了。");
      sync();
    } catch (Exception e) {
      tip("未保存，请检查可用空间");
    }
  }

  void refresh() {
    if (!active) return;
    long token = ++reload;
    String filter = query, pin = scope(), target = room;
    reads.execute(
        () -> {
          if (token != reload) return;
          try {
            List<JSONObject> rows = db.latest(filter, pin, target);
            ui(
                () -> {
                  if (token == reload) render(rows);
                });
          } catch (Exception e) {
            ui(
                () -> {
                  if (token == reload) tip("读取失败");
                });
          }
        });
  }

  String status(int wait, String state) {
    switch (wait) {
      case Journal.ASKING:
        return "回答中";
      case Journal.ANSWERED:
        return "本机已答";
      case Journal.FAILED:
        return "回答失败";
      case -1:
        return "未同步，内容或权限受限";
      case 1:
        return peer == null || offline ? "仅本机" : "待同步";
      default:
        return state.equals("pending") ? "等待回答" : state.equals("failed") ? "回答失败" : "";
    }
  }

  void openSource(String url) {
    if (!active || ReplyLinks.host(url).isEmpty()) return;
    try {
      startActivity(
          new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))
              .addCategory(Intent.CATEGORY_BROWSABLE));
    } catch (ActivityNotFoundException | SecurityException e) {
      tip("无法打开链接");
    }
  }

  void showAnswer(LinearLayout item, String answer, JSONArray sources) {
    TextView reply = label(answer, 16, ink);
    reply.setTextIsSelectable(true);
    SpannableString text = new SpannableString(answer);
    Matcher urls = ReplyLinks.URL.matcher(answer);
    while (urls.find()) {
      String url = urls.group();
      if (ReplyLinks.host(url).isEmpty()) continue;
      text.setSpan(
          new ClickableSpan() {
            @Override
            public void onClick(View widget) {
              openSource(url);
            }
          },
          urls.start(),
          urls.end(),
          SpannableString.SPAN_EXCLUSIVE_EXCLUSIVE);
    }
    if (text.getSpans(0, text.length(), ClickableSpan.class).length > 0) {
      reply.setText(text);
      reply.setLinkTextColor(accent);
      reply.setMovementMethod(LinkMovementMethod.getInstance());
    }
    item.addView(reply);
    for (int i = 0; sources != null && i < sources.length(); i++) {
      JSONObject source = sources.optJSONObject(i);
      if (source == null) continue;
      String url = source.optString("url"), host = ReplyLinks.host(url);
      String title = source.optString("title");
      if (!host.isEmpty()) {
        String caption = title.isEmpty() ? host : title + " · " + host;
        item.addView(button(caption + " ↗", () -> openSource(url)));
      } else if (url.startsWith("http://")) item.addView(label(title + " " + url, 13, ink));
    }
  }

  void render(List<JSONObject> rows) {
    try {
      boolean atBottom = follow || !scroller.canScrollVertically(1);
      follow = false;
      Map<String, View> previous = new HashMap<>();
      for (int i = 0; i < feed.getChildCount(); i++) {
        View child = feed.getChildAt(i);
        if (child.getTag() != null) previous.put((String) child.getTag(), child);
      }
      feed.removeAllViews();
      if (!query.isEmpty())
        feed.addView(
            button(
                "‹  返回对话    ·    " + query,
                () -> {
                  query = "";
                  follow = true;
                  refresh();
                }));
      if (rows.isEmpty() && query.isEmpty()) {
        View wave =
            new View(this) {
              protected void onDraw(Canvas canvas) {
                float radius = Math.min(getWidth() * .31f, getHeight() * .33f);
                canvas.translate(getWidth() / 2f, getHeight() / 2f);
                canvas.rotate(-18);
                Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
                paint.setColor(accent);
                paint.setAlpha(131);
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(Math.max(1, px(1) * .8f));
                Path path = new Path();
                for (int n = 0; n < 72; n++) {
                  double phase = n / 71.0;
                  path.rewind();
                  for (int i = 0; i <= 180; i++) {
                    double a = i * Math.PI / 90,
                        r =
                            radius
                                * (1 + .1 * Math.cos(3 * a + phase * 4.7) + .035 * Math.sin(5 * a));
                    float x = (float) (r * Math.cos(a)),
                        y =
                            (float)
                                (r * Math.sin(a) * Math.cos(phase * 2.7)
                                    + radius * .19 * Math.sin(a * 2 + phase * 5));
                    if (i == 0) path.moveTo(x, y);
                    else path.lineTo(x, y);
                  }
                  canvas.drawPath(path, paint);
                }
              }
            };
        wave.setContentDescription("语音对话");
        wave.setOnClickListener(v -> listen());
        feed.addView(wave, new LinearLayout.LayoutParams(-1, 0, 1));
        feed.addView(
            button("唤醒「" + prefs.getString("wake", "渡鸦") + "」", () -> startSpeech(true)), -1, -2);
      } else if (rows.isEmpty()) feed.addView(label("没有找到相关记录", 16, ink));
      Collections.reverse(rows);
      for (JSONObject r : rows) {
        int wait = r.optInt("waiting");
        String state = status(wait, r.optString("status"));
        String id = r.optString("id");
        boolean local =
            (peer == null || offline) && query.isEmpty() && turn.current(id) && wait == 1;
        String key = id + ":" + r.optLong("seq") + ":" + state + ":" + query.isEmpty();
        View cached = previous.get(key);
        if (!local && cached != null) {
          feed.addView(cached, -1, -2);
          continue;
        }
        LinearLayout item = line(false);
        if (!local) item.setTag(key);
        item.setPadding(0, px(6), 0, px(10));
        String caption =
            r.optString("scene")
                + ("note".equals(r.optString("kind")) ? "  ·  速记" : "")
                + "  "
                + state;
        item.addView(label(caption, 12, accent));
        String text = r.optString("text");
        TextView body = label(text.length() > 500 ? text.substring(0, 500) + "…" : text, 16, ink);
        body.setTextIsSelectable(true);
        body.setBackground(shape(soft, 15));
        item.addView(body);
        if (text.length() > 500)
          item.addView(
              button(
                  "查看全文",
                  () ->
                      new AlertDialog.Builder(this)
                          .setTitle(r.optString("title", "原文"))
                          .setMessage(text)
                          .setPositiveButton("完成", null)
                          .show()));
        if (!query.isEmpty())
          item.addView(
              button(
                  "接续此会话",
                  () -> {
                    stop();
                    room = r.optString("room", "main");
                    scene = r.optString("scene", "日常");
                    query = "";
                    follow = true;
                    refresh();
                  }));
        String answer = r.optString("answer");
        if (local) answer = localReply(text, rows);
        boolean failed = "failed".equals(r.optString("status"));
        if (failed || (wait < 0 && answer.isEmpty()))
          turn.finish(id, SystemClock.elapsedRealtime());
        if (wait == Journal.ASKING) item.addView(button("停止等待", () -> mobile.cancel(id)));
        if (wait == Journal.FAILED)
          item.addView(
              button(
                  "编辑重问",
                  () -> {
                    if (editor.length() != 0) {
                      tip("请先处理当前草稿");
                      return;
                    }
                    editor.setText(text);
                    editor.setSelection(editor.length());
                    editor.requestFocus();
                  }));
        if (!answer.isEmpty()) {
          showAnswer(item, answer, r.optJSONArray("sources"));
          if (local || "done".equals(r.optString("status"))) {
            String line = ReplyLinks.spoken(answer);
            item.addView(button("朗读", () -> speak(line)));
            if (query.isEmpty()
                && active
                && !listening
                && !spoken
                && turn.finish(id, SystemClock.elapsedRealtime())) speak(line);
          }
        }
        feed.addView(item, -1, -2);
      }
      if (query.isEmpty() && atBottom) scroller.post(() -> scroller.scrollTo(0, feed.getHeight()));
    } catch (Exception e) {
      tip("读取失败");
    }
  }

  abstract void speak(String text);

  void chooseVoice() {
    try {
      android.util.Log.i("RavenVoice", "chooser_open");
      JSONArray voices = VoiceOutput.voices(this);
      String[] names = new String[voices.length()];
      for (int i = 0; i < names.length; i++) {
        JSONObject v = voices.getJSONObject(i);
        names[i] = v.getString("name") + "   ·   " + v.getString("style");
      }
      new AlertDialog.Builder(this)
          .setTitle("音色与试听")
          .setItems(
              names,
              (dialog, i) -> {
                prefs.edit().putInt("voice", i).apply();
                dialog.dismiss();
                speak(voices.optJSONObject(i).optString("sample"));
              })
          .setNegativeButton("取消", null)
          .show();
    } catch (Exception e) {
      android.util.Log.w("RavenVoice", "chooser_failed=" + e.getClass().getSimpleName());
      tip("无法读取音色");
    }
  }

  static int overlap(String question, String note) {
    int matches = 0;
    Set<String> seen = new HashSet<>();
    for (int i = 0; i + 1 < Math.min(80, question.length()); i++) {
      String pair = question.substring(i, i + 2);
      if (Character.isLetterOrDigit(pair.charAt(0))
          && Character.isLetterOrDigit(pair.charAt(1))
          && note.contains(pair)
          && seen.add(pair)) {
        matches++;
        i++;
      }
    }
    return matches;
  }

  String localReply(String question, List<JSONObject> rows) {
    int best = 1;
    String match = "";
    boolean tie = false;
    for (JSONObject row : rows) {
      if (!"note".equals(row.optString("kind")) || row.optInt("waiting") < 0) continue;
      String note = row.optString("text");
      int score = overlap(question, note);
      if (score > best) {
        best = score;
        match = note;
        tie = false;
      } else if (score == best && score > 1 && !match.equals(note)) tie = true;
    }
    if (tie) return "有多条相关速记，请在本机检索中查看。";
    if (match.isEmpty()) return "没找到相关速记。可以在上方选择模型，直接用手机提问。";
    return "本机速记 · " + (match.length() > 180 ? match.substring(0, 180) + "…" : match);
  }

  void search() {
    stop();
    EditText input = new EditText(this);
    input.setHint("输入资料或对话内容");
    new AlertDialog.Builder(this)
        .setTitle("本机检索")
        .setView(input)
        .setPositiveButton(
            "搜索",
            (d, w) -> {
              query = input.getText().toString().trim();
              refresh();
            })
        .setNegativeButton("取消", null)
        .show();
  }

  void options() {
    stop();
    new AlertDialog.Builder(this)
        .setTitle("设置")
        .setItems(
            new String[] {
              mobile.direct() ? "对话模型 · " + mobile.provider() : "对话模型",
              "音色与试听",
              "扫码连接电脑",
              "只读测试任务",
              "查询上次动作",
              "停止连接",
              "主题色",
              "唤醒词 · " + prefs.getString("wake", "渡鸦"),
              "前台等待唤醒",
              "返回主会话",
              "存储位置",
              "离线语音自检"
            },
            (d, n) -> {
              if (n == 0) {
                mobile.settings();
                return;
              }
              if (n == 1) {
                chooseVoice();
                return;
              }
              n -= 2;
              switch (n) {
                case 0:
                  scan();
                  break;
                case 1:
                case 2:
                  action(n == 1);
                  break;
                case 3:
                  peer = null;
                  updateModelLabel();
                  offline = false;
                  handler.removeCallbacks(pulse);
                  prefs.edit().remove("peer").apply();
                  connection.setText("已停止连接");
                  refresh();
                  break;
                case 4:
                  new AlertDialog.Builder(this)
                      .setTitle("外观")
                      .setItems(
                          new String[] {"晴空蓝", "极光夜", "暖杏", "松柏", "雾紫"},
                          (a, i) -> {
                            prefs.edit().putInt("theme", i).apply();
                            buildScreen(
                                editor.getText().toString(), connection.getText().toString());
                            refresh();
                          })
                      .show();
                  break;
                case 5:
                  EditText word = new EditText(this);
                  word.setText(prefs.getString("wake", "渡鸦"));
                  new AlertDialog.Builder(this)
                      .setTitle("自定义唤醒词")
                      .setView(word)
                      .setPositiveButton(
                          "保存",
                          (a, i) -> {
                            String s = word.getText().toString().trim();
                            if (s.length() > 0 && s.length() <= 16)
                              prefs.edit().putString("wake", s).apply();
                          })
                      .show();
                  break;
                case 6:
                  startSpeech(true);
                  break;
                case 7:
                  room = "main";
                  scene = "日常";
                  query = "";
                  follow = true;
                  refresh();
                  break;
                case 8:
                  new AlertDialog.Builder(this)
                      .setTitle("应用私有存储")
                      .setMessage(getDatabasePath("raven.db").toString())
                      .setPositiveButton("完成", null)
                      .show();
                  break;
                case 9:
                  voiceCheck();
                  break;
              }
            })
        .show();
  }

  void scan() {
    if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
      requestPermissions(new String[] {Manifest.permission.CAMERA}, 2);
      return;
    }
    startActivityForResult(new Intent(this, ScanActivity.class), 3);
  }

  @Override
  public void onActivityResult(int req, int result, Intent data) {
    super.onActivityResult(req, result, data);
    if (req != 3 || result != RESULT_OK) return;
    try {
      JSONObject cfg = new JSONObject(data.getStringExtra("qr"));
      if (cfg.getInt("v") != 1) throw new Exception();
      new AlertDialog.Builder(this)
          .setTitle("连接 " + cfg.getString("pc") + "？")
          .setMessage("同意与这台电脑同步本机问答、速记和资料？手机模型的回答只同步结果，其他提问可由电脑按其模型设置处理。")
          .setNegativeButton("取消", null)
          .setPositiveButton("确认配对", (d, w) -> pair(cfg))
          .show();
    } catch (Exception e) {
      tip("无效的配对码");
    }
  }

  void pair(JSONObject cfg) {
    io.execute(
        () -> {
          try {
            Peer p = new Peer(cfg);
            p.alias = "raven_" + Peer.id();
            JSONObject r =
                p.call(
                    "/v1/enroll",
                    new JSONObject()
                        .put("ticket", cfg.getString("ticket"))
                        .put(
                            "name",
                            Build.MODEL
                                .substring(0, Math.min(32, Build.MODEL.length()))
                                .replaceAll("[^a-zA-Z0-9 .()-]", "_"))
                        .put("pub", Peer.newKey(p.alias)));
            p.device = r.getString("id");
            cfg.remove("ticket");
            cfg.put("id", p.device).put("alias", p.alias);
            ui(
                () ->
                    new AlertDialog.Builder(this)
                        .setTitle("核对验证码  " + r.optString("code"))
                        .setMessage("确认电脑上显示的六位数字相同，并在电脑上允许连接。")
                        .setPositiveButton(
                            "一致，连接",
                            (d, w) -> {
                              peer = p;
                              updateModelLabel();
                              offline = false;
                              prefs
                                  .edit()
                                  .putString("peer", cfg.toString())
                                  .putString("scope", p.pin)
                                  .apply();
                              db.attach(p.pin);
                              refresh();
                              sync();
                            })
                        .setNegativeButton("取消", null)
                        .show());
          } catch (Exception e) {
            ui(() -> tip("配对失败，请检查局域网和二维码有效期"));
          }
        });
  }

  void action(boolean fresh) {
    Peer p = peer;
    if (p == null) {
      tip("请先配对电脑");
      return;
    }
    String id = fresh ? Peer.id() : prefs.getString("last", "");
    if (id.isEmpty()) {
      tip("暂无动作");
      return;
    }
    long deadline = System.currentTimeMillis() + 14000;
    io.execute(
        () -> {
          try {
            if (fresh && !prefs.edit().putString("last", id).commit()) throw new Exception();
            JSONObject result =
                fresh
                    ? p.call(
                        "/v1/actions",
                        new JSONObject()
                            .put("id", id)
                            .put("kind", "status")
                            .put("target", "pc")
                            .put("expires", deadline))
                    : p.call("/v1/actions/" + id, null);
            ui(
                () ->
                    tip(
                        "expired".equals(result.optString("status"))
                            ? "任务已过期，未执行"
                            : result.optString("result")
                                + "  执行 "
                                + result.optInt("executed")
                                + " 次"));
          } catch (Exception e) {
            ui(() -> tip("结果未知，请查询上次动作"));
          }
        });
  }

  final Runnable pulse = this::sync;
  int offlineRetry;

  static int nextOfflineRetry(int previous) {
    return Math.min(15000, Math.max(3000, previous * 2));
  }

  void sync() {
    handler.removeCallbacks(pulse);
    Peer p = peer;
    if (p == null || !active) return;
    if (syncing) {
      syncAgain = true;
      return;
    }
    syncing = true;
    syncAgain = false;
    io.execute(
        () -> {
          Journal.Progress progress = new Journal.Progress();
          String error = "";
          try {
            db.sync(p, progress, () -> active && peer == p);
          } catch (Peer.Failure e) {
            error = e.code == 403 ? "未授权或已撤销" : e.code == 429 ? "电脑繁忙，稍后重试" : "连接异常，请核对时间与配对";
          } catch (java.io.IOException e) {
            progress.offline = true;
            error = "电脑离线   ·   保存到本机";
          } catch (Exception e) {
            error = "同步失败，请检查存储空间";
          }
          String failure = error;
          ui(() -> syncFinished(p, progress, failure));
        });
  }

  void syncFinished(Peer p, Journal.Progress progress, String error) {
    syncing = false;
    if (!active || peer == null) return;
    if (peer != p) {
      sync();
      return;
    }
    boolean wasOffline = offline;
    offline = progress.offline;
    long now = SystemClock.elapsedRealtime();
    connection.setText(
        !error.isEmpty()
            ? error
            : p.mobileRetryAt > now ? "请升级电脑端以同步手机问答" : "已连接电脑   ·   " + scene);
    if (progress.dirty || wasOffline != offline) refresh();
    int delay = error.isEmpty() && !mobile.direct() ? turn.pollDelay(now) : 3000;
    if (offline) {
      offlineRetry = nextOfflineRetry(wasOffline ? offlineRetry : 0);
      delay = offlineRetry;
    }
    if (syncAgain || (error.isEmpty() && progress.more)) delay = 0;
    handler.postDelayed(pulse, delay);
  }

  void listen() {
    if (listening || spoken) {
      stop();
      return;
    }
    startSpeech(false);
  }

  void stop() {
    turn.cancelVoice();
    spoken = false;
    listening = false;
    if (tts != null) tts.stop();
    mic.setText("●   开始对话");
  }

  abstract void startSpeech(boolean wake);

  abstract void voiceCheck();

  @Override
  public void onRequestPermissionsResult(int req, String[] p, int[] r) {
    super.onRequestPermissionsResult(req, p, r);
    if (r.length == 0 || r[0] != PackageManager.PERMISSION_GRANTED) {
      tip("权限未授予");
      return;
    }
    if (req == 2) scan();
    else startSpeech(req == 4);
  }

  @Override
  public void onResume() {
    super.onResume();
    active = true;
    refresh();
    handler.post(pulse);
  }

  @Override
  public void onPause() {
    active = false;
    reload++;
    handler.removeCallbacks(pulse);
    stop();
    prefs.edit().putString("draft", editor.getText().toString()).apply();
    super.onPause();
  }

  @Override
  public void onDestroy() {
    mobile.close();
    if (tts != null) tts.shutdown();
    reload++;
    io.execute(
        () -> {
          reads.execute(db::close);
          reads.shutdown();
        });
    io.shutdown();
    super.onDestroy();
  }
}
