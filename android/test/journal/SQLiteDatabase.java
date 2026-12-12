package android.database.sqlite;

import android.database.Cursor;
import java.io.*;
import org.json.*;

public final class SQLiteDatabase {
  private boolean commit;
  private final Process process;
  private final BufferedReader read;
  private final PrintWriter write;

  public SQLiteDatabase() {
    try {
      process =
          new ProcessBuilder(
                  System.getProperty("python"),
                  "-X",
                  "utf8",
                  "scripts/check_journal.py",
                  "--sqlite")
              .redirectError(ProcessBuilder.Redirect.INHERIT)
              .start();
      read = new BufferedReader(new InputStreamReader(process.getInputStream(), "UTF-8"));
      write = new PrintWriter(new OutputStreamWriter(process.getOutputStream(), "UTF-8"), true);
    } catch (Exception e) {
      throw new RuntimeException(e);
    }
  }

  public boolean isReadOnly() {
    return false;
  }

  public String getPath() {
    return "raven-test-memory";
  }

  public void execSQL(String sql) {
    execute(sql, new Object[0]);
  }

  public void execSQL(String sql, Object[] data) {
    execute(sql, data);
  }

  public Cursor rawQuery(String sql, String[] args) {
    return new Cursor(execute(sql, args));
  }

  public int delete(String name, String where, String[] args) {
    execute("DELETE FROM " + name + " WHERE " + where, args);
    return 1;
  }

  private JSONArray execute(String sql, Object[] args) {
    try {
      write.println(
          new JSONArray().put(sql).put(args == null ? new JSONArray() : new JSONArray(args)));
      return new JSONArray(read.readLine());
    } catch (Exception e) {
      throw new RuntimeException(sql, e);
    }
  }

  public void beginTransactionNonExclusive() {
    execSQL("BEGIN IMMEDIATE");
    commit = false;
  }

  public void setTransactionSuccessful() {
    commit = true;
  }

  public void endTransaction() {
    execSQL(commit ? "COMMIT" : "ROLLBACK");
  }

  public void close() throws Exception {
    write.close();
    if (process.waitFor() != 0) throw new AssertionError("SQLite worker");
  }
}
