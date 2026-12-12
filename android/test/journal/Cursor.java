package android.database;

import org.json.*;

public final class Cursor implements AutoCloseable {
  private final JSONArray rows;
  int i = -1;

  public Cursor(JSONArray rows) {
    this.rows = rows;
  }

  public boolean moveToNext() {
    return ++i < rows.length();
  }

  public boolean moveToFirst() {
    i = -1;
    return moveToNext();
  }

  public String getString(int pos) {
    return rows.optJSONArray(i).optString(pos);
  }

  public int getInt(int pos) {
    return rows.optJSONArray(i).optInt(pos);
  }

  public long getLong(int pos) {
    return rows.optJSONArray(i).optLong(pos);
  }

  public void close() {}
}
