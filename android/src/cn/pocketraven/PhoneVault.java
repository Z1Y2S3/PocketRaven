package cn.pocketraven;

import static java.nio.charset.StandardCharsets.UTF_8;

import android.content.SharedPreferences;
import android.security.keystore.*;
import java.io.IOException;
import java.security.*;
import java.util.Base64;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import org.json.JSONObject;

/** App-private settings only contain per-provider ciphertext bound to its provider name. */
final class PhoneVault {
  final SharedPreferences prefs;

  PhoneVault(SharedPreferences prefs) {
    this.prefs = prefs;
  }

  private static SecretKey key(String name, boolean create) throws Exception {
    KeyStore store = KeyStore.getInstance("AndroidKeyStore");
    store.load(null);
    String alias = "pocket.raven.model." + name;
    if (store.containsAlias(alias)) return (SecretKey) store.getKey(alias, null);
    if (!create) throw new GeneralSecurityException();
    KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
    generator.init(
        new KeyGenParameterSpec.Builder(
                alias, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setKeySize(256)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .build());
    return generator.generateKey();
  }

  static String seal(String name, SecretKey key, String data) throws Exception {
    Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
    c.init(Cipher.ENCRYPT_MODE, key);
    c.updateAAD(name.getBytes(UTF_8));
    return Base64.getEncoder().encodeToString(c.getIV())
        + "."
        + Base64.getEncoder().encodeToString(c.doFinal(data.getBytes(UTF_8)));
  }

  static String unseal(String name, SecretKey key, String data) throws Exception {
    String[] p = data.split("\\.", 2);
    Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
    c.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, Base64.getDecoder().decode(p[0])));
    c.updateAAD(name.getBytes(UTF_8));
    return new String(c.doFinal(Base64.getDecoder().decode(p[1])), UTF_8);
  }

  boolean has(String name) {
    return prefs.contains("secret." + name);
  }

  JSONObject read(String name) throws Exception {
    String raw = prefs.getString("secret." + name, "");
    if (raw.isEmpty()) return new JSONObject();
    return new JSONObject(unseal(name, key(name, false), raw));
  }

  void stage(SharedPreferences.Editor edit, String name, JSONObject data) throws Exception {
    edit.putString("secret." + name, seal(name, key(name, true), data.toString()));
  }

  void save(String name, JSONObject data) throws Exception {
    SharedPreferences.Editor edit = prefs.edit();
    stage(edit, name, data);
    if (!edit.commit()) throw new IOException();
  }

  void clear(String name) throws Exception {
    KeyStore store = KeyStore.getInstance("AndroidKeyStore");
    store.load(null);
    store.deleteEntry("pocket.raven.model." + name);
    if (!prefs.edit().remove("secret." + name).commit()) throw new IOException();
  }
}
