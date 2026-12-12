package cn.pocketraven;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.os.SystemClock;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.BooleanSupplier;
import org.json.*;

final class Journal extends SQLiteOpenHelper {
  // pending=1 submits a note/question; mobile turns never enter that queue.
  static final int ASKING = 2, ANSWERED = 3, FAILED = -2;
  private static final Set<String> opened = new HashSet<>();

  Journal(Context context) {
    super(context, "raven.db", null, 1);
    setWriteAheadLoggingEnabled(true);
  }

  @Override
  public void onCreate(SQLiteDatabase db) {
    db.execSQL(
        "CREATE TABLE items(id TEXT PRIMARY KEY,created INTEGER,body TEXT,pending INTEGER,scope"
            + " TEXT, room TEXT, kind TEXT, searchable TEXT)");
    db.execSQL("CREATE INDEX recent ON items(created DESC)");
    db.execSQL("CREATE TABLE cursors(scope TEXT PRIMARY KEY,seq INTEGER)");
  }

  @Override
  public void onUpgrade(SQLiteDatabase db, int v, int next) {
    throw new IllegalStateException("不支持的数据版本");
  }

  @Override
  public void onOpen(SQLiteDatabase db) {
    if (db.isReadOnly()) return;
    synchronized (opened) {
      if (opened.contains(db.getPath())) return;
      List<String> interrupted = new ArrayList<>();
      try (Cursor c = db.rawQuery("SELECT id FROM items WHERE pending=2", null)) {
        while (c.moveToNext()) interrupted.add(c.getString(0));
      }
      for (String id : interrupted) {
        try {
          finishMobile(db, id, "上次回答中断，请重新提问。", false);
        } catch (JSONException e) {
          db.execSQL("UPDATE items SET pending=-2 WHERE id=? AND pending=2", new Object[] {id});
        }
      }
      opened.add(db.getPath());
    }
  }

  JSONObject add(
      String kind,
      String text,
      String scope,
      String room,
      String scene,
      boolean direct,
      String instant)
      throws Exception {
    String id = Peer.id();
    long created = System.currentTimeMillis();
    JSONObject row =
        new JSONObject()
            .put("id", id)
            .put("created", created)
            .put("kind", kind)
            .put("room", room)
            .put("scene", scene)
            .put("text", text);
    int pending = direct ? ASKING : 1;
    String searchable = text;
    if (!instant.isEmpty()) {
      row.put("status", "done").put("answer", instant);
      pending = ANSWERED;
      searchable += " " + instant;
    } else if (direct) row.put("status", "pending");
    getWritableDatabase()
        .execSQL(
            "INSERT INTO items VALUES(?,?,?,?,?,?,?,?)",
            new Object[] {id, created, row.toString(), pending, scope, room, kind, searchable});
    return row;
  }

  void finishMobile(String id, String answer, boolean success) throws JSONException {
    finishMobile(getWritableDatabase(), id, answer, success);
  }

  private static void finishMobile(SQLiteDatabase db, String id, String answer, boolean success)
      throws JSONException {
    JSONObject row;
    try (Cursor c =
        db.rawQuery("SELECT body FROM items WHERE id=? AND pending=2", new String[] {id})) {
      if (!c.moveToFirst()) return;
      row = new JSONObject(c.getString(0));
    }
    row.put("status", success ? "done" : "failed").put("answer", answer);
    db.execSQL(
        "UPDATE items SET body=?,pending=?,searchable=? WHERE id=? AND pending=2",
        new Object[] {
          row.toString(), success ? ANSWERED : FAILED, row.getString("text") + " " + answer, id
        });
  }

  List<JSONObject> mobileHistory(JSONObject current) throws JSONException {
    List<JSONObject> history = new ArrayList<>();
    String id = current.getString("id");
    try (Cursor c =
        getReadableDatabase()
            .rawQuery(
                "SELECT body FROM items WHERE scope=(SELECT scope FROM items WHERE id=?) AND room=?"
                    + " AND created<? AND id<>? AND kind='turn' AND pending IN (0,3) ORDER BY"
                    + " created DESC,rowid DESC",
                new String[] {
                  id, current.getString("room"), Long.toString(current.getLong("created")), id
                })) {
      while (history.size() < 4 && c.moveToNext()) {
        JSONObject row = new JSONObject(c.getString(0));
        if (!"done".equals(row.optString("status"))
            || !current.getString("scene").equals(row.optString("scene"))) continue;
        history.add(
            0,
            new JSONObject()
                .put("text", row.getString("text"))
                .put("answer", row.getString("answer")));
      }
    }
    return history;
  }

  List<JSONObject> latest(String query, String scope, String room) throws Exception {
    ArrayList<JSONObject> list = new ArrayList<>();
    try (Cursor c =
        getReadableDatabase()
            .rawQuery(
                "SELECT body,pending FROM items WHERE (scope='' OR scope=?) AND "
                    + (query.isEmpty()
                        ? "room=? AND kind IN ('note','turn')"
                        : "instr(searchable,?)>0")
                    + " ORDER BY created DESC,rowid DESC LIMIT 120",
                new String[] {scope, query.isEmpty() ? room : query})) {
      while (c.moveToNext()) {
        JSONObject row = new JSONObject(c.getString(0));
        list.add(row.put("waiting", c.getInt(1)));
      }
    }
    return list;
  }

  void attach(String scope) {
    getWritableDatabase()
        .execSQL(
            "UPDATE items SET scope=? WHERE pending IN (1,2,3) AND scope=''", new Object[] {scope});
  }

  List<JSONObject> outbox(String scope, int state) throws Exception {
    ArrayList<JSONObject> list = new ArrayList<>();
    try (Cursor c =
        getReadableDatabase()
            .rawQuery(
                "SELECT body FROM items WHERE pending=? AND scope=? ORDER BY created,rowid LIMIT 5",
                new String[] {Integer.toString(state), scope})) {
      while (c.moveToNext()) list.add(new JSONObject(c.getString(0)));
    }
    return list;
  }

  void reject(String id) {
    getWritableDatabase().execSQL("UPDATE items SET pending=-1 WHERE id=?", new Object[] {id});
  }

  long cursor(String scope) {
    try (Cursor c =
        getReadableDatabase()
            .rawQuery("SELECT seq FROM cursors WHERE scope=?", new String[] {scope})) {
      return c.moveToFirst() ? c.getLong(0) : 0;
    }
  }

  void merge(JSONArray items, String scope, long seq) throws Exception {
    SQLiteDatabase db = getWritableDatabase();
    db.beginTransactionNonExclusive();
    try {
      for (int i = 0; i < items.length(); i++) {
        JSONObject row = items.getJSONObject(i);
        String id = row.getString("id");
        if ("deleted".equals(row.optString("status")))
          db.delete("items", "id=? AND scope=?", new String[] {id, scope});
        else
          db.execSQL(
              "INSERT OR REPLACE INTO items VALUES(?,?,?,0,?,?,?,?)",
              new Object[] {
                id,
                row.getLong("created"),
                row.toString(),
                scope,
                row.getString("room"),
                row.getString("kind"),
                row.optString("title") + " " + row.getString("text") + " " + row.optString("answer")
              });
      }
      if (seq > 0)
        db.execSQL("INSERT OR REPLACE INTO cursors VALUES(?,?)", new Object[] {scope, seq});
      db.setTransactionSuccessful();
    } finally {
      db.endTransaction();
    }
  }

  static final class Progress {
    boolean dirty, more, offline;
  }

  void sync(Peer peer, Progress progress, BooleanSupplier current) throws Exception {
    if (!current.getAsBoolean()) return;
    long cursor = cursor(peer.pin);
    JSONObject changes = peer.call("/v1/events?cursor=" + cursor, null);
    if (!current.getAsBoolean()) return;
    JSONArray items = changes.getJSONArray("items");
    if (items.length() > 0) {
      long next = changes.getLong("cursor");
      if (next <= cursor) throw new JSONException("同步游标未前进");
      merge(items, peer.pin, next);
      progress.dirty = true;
    }
    if (changes.getBoolean("more")) {
      progress.more = progress.dirty;
      return;
    }
    send(peer, progress, current, false);
    if (SystemClock.elapsedRealtime() >= peer.mobileRetryAt) send(peer, progress, current, true);
  }

  private void send(Peer peer, Progress progress, BooleanSupplier current, boolean direct)
      throws Exception {
    List<JSONObject> queue = outbox(peer.pin, direct ? ANSWERED : 1);
    for (JSONObject row : queue) {
      if (!current.getAsBoolean()) return;
      try {
        if (direct) row.remove("status");
        JSONObject result = peer.call(direct ? "/v1/mobile-turns" : "/v1/messages", row);
        if (!current.getAsBoolean()) return;
        merge(new JSONArray().put(result), peer.pin, 0);
      } catch (Peer.Failure e) {
        if (!current.getAsBoolean()) return;
        if (direct && e.code == 404) {
          peer.mobileRetryAt = SystemClock.elapsedRealtime() + 60000;
          return;
        }
        if (e.code == 422 || e.code == 409 || e.code == 413 || e.code == 403) {
          if (e.code == 403) peer.call("/v1/events?cursor=" + cursor(peer.pin), null);
          reject(row.getString("id"));
        } else throw e;
      }
      progress.dirty = true;
    }
    if (queue.size() == 5) progress.more = true;
  }
}
