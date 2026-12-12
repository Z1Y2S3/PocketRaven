package cn.pocketraven;

import java.io.IOException;
import java.util.*;
import org.json.*;

class Peer {
  public final String pin = "our-pc";
  long mobileRetryAt;
  List<String> submitted = new ArrayList<>(), routes = new ArrayList<>();
  JSONObject response;

  Peer() throws JSONException {
    response = new JSONObject().put("items", new JSONArray()).put("more", false).put("cursor", 0);
  }

  JSONObject payload;
  int fail;

  public JSONObject call(String path, JSONObject row) throws Exception {
    if (path.startsWith("/v1/events?cursor=")) return response;
    routes.add(path);
    submitted.add(row.getString("id"));
    payload = new JSONObject(row.toString());
    if (fail > 0) throw new Failure(fail);
    return new JSONObject(row.toString())
        .put("status", path.endsWith("mobile-turns") ? "done" : "pending");
  }

  static String id() {
    return UUID.randomUUID().toString().replace("-", "");
  }

  static class Failure extends IOException {
    int code;

    Failure(int code) {
      this.code = code;
    }
  }
}
