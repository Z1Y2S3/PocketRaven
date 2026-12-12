package cn.pocketraven;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.security.spec.ECGenParameterSpec;
import java.util.UUID;
import javax.net.ssl.*;
import org.json.JSONObject;

final class Peer {
  static String id() {
    return UUID.randomUUID().toString().replace("-", "");
  }

  static String hex(byte[] b) {
    StringBuilder s = new StringBuilder();
    for (byte k : b) s.append(String.format("%02x", k & 255));
    return s.toString();
  }

  static String hash(byte[] b) throws GeneralSecurityException {
    return hex(MessageDigest.getInstance("SHA-256").digest(b));
  }

  static String base64(byte[] bytes) {
    return Base64.encodeToString(bytes, Base64.NO_WRAP);
  }

  static String newKey(String alias) throws Exception {
    KeyPairGenerator gen = KeyPairGenerator.getInstance("EC", "AndroidKeyStore");
    gen.initialize(
        new KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .build());
    return base64(gen.generateKeyPair().getPublic().getEncoded());
  }

  static KeyStore keys() throws Exception {
    KeyStore store = KeyStore.getInstance("AndroidKeyStore");
    store.load(null);
    return store;
  }

  final String url, pin;
  final SSLContext tls;
  String device, alias;
  long mobileRetryAt;

  Peer(JSONObject conf) throws Exception {
    url = conf.getString("url");
    pin = conf.getString("pin");
    device = conf.optString("id");
    alias = conf.optString("alias");
    if (!url.matches("https://[0-9.]+:[0-9]{1,5}")
        || !pin.matches("[0-9a-f]{64}")
        || !InetAddress.getByName(new URL(url).getHost()).isSiteLocalAddress())
      throw new IOException("局域网地址无效");
    tls = SSLContext.getInstance("TLS");
    tls.init(
        null,
        new TrustManager[] {
          new X509TrustManager() {
            public void checkClientTrusted(X509Certificate[] chain, String auth)
                throws CertificateException {
              throw new CertificateException();
            }

            public X509Certificate[] getAcceptedIssuers() {
              return new X509Certificate[0];
            }

            public void checkServerTrusted(X509Certificate[] chain, String auth)
                throws CertificateException {
              try {
                if (chain.length == 0 || !pin.equals(hash(chain[0].getEncoded())))
                  throw new CertificateException();
                chain[0].checkValidity();
              } catch (GeneralSecurityException e) {
                throw new CertificateException(e);
              }
            }
          }
        },
        null);
  }

  JSONObject call(String path, JSONObject data) throws Exception {
    HttpsURLConnection c = (HttpsURLConnection) new URL(url + path).openConnection(Proxy.NO_PROXY);
    c.setSSLSocketFactory(tls.getSocketFactory());
    c.setHostnameVerifier(
        (h, s) -> {
          try {
            return pin.equals(hash(s.getPeerCertificates()[0].getEncoded()));
          } catch (Exception err) {
            return false;
          }
        });
    c.setInstanceFollowRedirects(false);
    c.setConnectTimeout(3000);
    c.setReadTimeout(6000);
    c.setUseCaches(false);
    String method = data == null ? "GET" : "POST";
    c.setRequestMethod(method);
    byte[] bytes = data == null ? new byte[0] : data.toString().getBytes(StandardCharsets.UTF_8);
    if (!path.equals("/v1/enroll")) {
      String now = "" + System.currentTimeMillis(), nonce = id();
      Signature signer = Signature.getInstance("SHA256withECDSA");
      signer.initSign((PrivateKey) keys().getKey(alias, null));
      signer.update(
          String.join("\n", device, now, nonce, method, path, hash(bytes))
              .getBytes(StandardCharsets.UTF_8));
      c.setRequestProperty("x-device", device);
      c.setRequestProperty("x-time", now);
      c.setRequestProperty("x-nonce", nonce);
      c.setRequestProperty("x-sign", base64(signer.sign()));
    }
    try {
      if (data != null) {
        c.setRequestProperty("Content-Type", "application/json");
        c.setFixedLengthStreamingMode(bytes.length);
        c.setDoOutput(true);
        try (OutputStream out = c.getOutputStream()) {
          out.write(bytes);
        }
      }
      int code = c.getResponseCode();
      if (code != 200) throw new Failure(code);
      try (InputStream in = c.getInputStream();
          ByteArrayOutputStream buf = new ByteArrayOutputStream()) {
        byte[] part = new byte[8192];
        int n;
        while ((n = in.read(part)) != -1) {
          if (buf.size() + n > 2000000) throw new IOException();
          buf.write(part, 0, n);
        }
        return new JSONObject(buf.toString("UTF-8"));
      }
    } finally {
      c.disconnect();
    }
  }

  static class Failure extends IOException {
    final int code;

    Failure(int code) {
      this.code = code;
    }
  }
}
