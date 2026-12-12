package android.database.sqlite;

import android.content.Context;

public abstract class SQLiteOpenHelper {
  public static SQLiteDatabase db;

  public SQLiteOpenHelper(Context c, String path, Object ignored, int version) {}

  public void setWriteAheadLoggingEnabled(boolean enabled) {}

  public abstract void onCreate(SQLiteDatabase db);

  public abstract void onUpgrade(SQLiteDatabase db, int v, int next);

  public void onOpen(SQLiteDatabase db) {}

  public SQLiteDatabase getWritableDatabase() {
    if (db == null) {
      db = new SQLiteDatabase();
      onCreate(db);
    }
    onOpen(db);
    return db;
  }

  public SQLiteDatabase getReadableDatabase() {
    return getWritableDatabase();
  }
}
