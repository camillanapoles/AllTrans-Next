/*
 * Copyright 2017 Akhil Kedia
 * This file is part of AllTrans.
 *
 * AllTrans is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * AllTrans is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with AllTrans. If not, see <http://www.gnu.org/licenses/>.
 *
 */

package akhil.alltrans.next;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * Versioned JSON export/import of the global settings and every per-app
 * preference file. The backup contains the subscription key in plain text, so
 * the UI always warns the user before writing it to shared storage.
 */
class BackupManager {
    static final String FORMAT = "alltrans-backup";
    static final int SCHEMA = 1;
    static final String GLOBAL_PREFS = "AllTransPref";
    static final String META_PREFS = "AllTransMeta";

    private BackupManager() {
    }

    static class BackupInfo {
        long createdAt;
        String createdAtText = "";
        String appVersion = "?";
        int appVersionCode;
        int globalCount;
        int appCount;
        String[] appPackages = new String[0];
        boolean hasSubscriptionKey;
    }

    static class RestoreResult {
        int globalCount;
        int appCount;
        String backupVersion = "?";
        String backupDate = "";
    }

    static String suggestedFileName() {
        String stamp = new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(new Date());
        return "AllTrans-backup-v" + BuildConfig.VERSION_NAME + "-" + stamp + ".json";
    }

    static String formatDate(long timestamp) {
        if (timestamp <= 0) {
            return "";
        }
        return new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.getDefault())
                .format(new Date(timestamp));
    }

    static SharedPreferences meta(Context context) {
        return sharedPrefUtils.getSharedPreferences(context, META_PREFS);
    }

    static String getTargetPackage(Context context) {
        return meta(context).getString("doctor_target_package", "");
    }

    static void setTargetPackage(Context context, String packageName) {
        meta(context).edit().putString("doctor_target_package", packageName).apply();
    }

    static long getLastBackupAt(Context context) {
        return meta(context).getLong("last_backup_at", 0L);
    }

    static String getLastBackupVersion(Context context) {
        return meta(context).getString("last_backup_version", "");
    }

    static int getLastBackupAppCount(Context context) {
        return meta(context).getInt("last_backup_apps", 0);
    }

    private static JSONObject encodePrefs(Map<String, ?> all) throws JSONException {
        JSONObject out = new JSONObject();
        List<String> keys = new ArrayList<>(all.keySet());
        Collections.sort(keys);
        for (String key : keys) {
            Object value = all.get(key);
            if (value == null) {
                continue;
            }
            JSONObject encoded = new JSONObject();
            if (value instanceof Boolean) {
                encoded.put("t", "b");
                encoded.put("v", value);
            } else if (value instanceof String) {
                encoded.put("t", "s");
                encoded.put("v", value);
            } else if (value instanceof Integer) {
                encoded.put("t", "i");
                encoded.put("v", value);
            } else if (value instanceof Long) {
                encoded.put("t", "l");
                encoded.put("v", value);
            } else if (value instanceof Float) {
                encoded.put("t", "f");
                encoded.put("v", ((Float) value).doubleValue());
            } else if (value instanceof Set) {
                JSONArray array = new JSONArray();
                for (Object item : (Set<?>) value) {
                    if (item != null) {
                        array.put(String.valueOf(item));
                    }
                }
                encoded.put("t", "set");
                encoded.put("v", array);
            } else {
                encoded.put("t", "s");
                encoded.put("v", String.valueOf(value));
            }
            out.put(key, encoded);
        }
        return out;
    }

    private static Map<String, Object> decodePrefs(JSONObject obj) throws JSONException {
        Map<String, Object> out = new LinkedHashMap<>();
        Iterator<String> keys = obj.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            JSONObject encoded = obj.optJSONObject(key);
            if (encoded == null) {
                throw new JSONException("Invalid preference entry: " + key);
            }
            String type = encoded.optString("t", "");
            switch (type) {
                case "b":
                    out.put(key, encoded.getBoolean("v"));
                    break;
                case "s":
                    out.put(key, encoded.getString("v"));
                    break;
                case "i":
                    out.put(key, encoded.getInt("v"));
                    break;
                case "l":
                    out.put(key, encoded.getLong("v"));
                    break;
                case "f":
                    out.put(key, (float) encoded.getDouble("v"));
                    break;
                case "set":
                    JSONArray array = encoded.getJSONArray("v");
                    Set<String> values = new HashSet<>();
                    for (int i = 0; i < array.length(); i++) {
                        values.add(array.getString(i));
                    }
                    out.put(key, values);
                    break;
                default:
                    throw new JSONException("Unknown preference type: " + type);
            }
        }
        return out;
    }

    private static boolean writePrefs(SharedPreferences prefs, Map<String, Object> values) {
        SharedPreferences.Editor editor = prefs.edit().clear();
        for (Map.Entry<String, Object> entry : values.entrySet()) {
            String key = entry.getKey();
            Object value = entry.getValue();
            if (key == null || value == null) {
                continue;
            }
            if (value instanceof Boolean) {
                editor.putBoolean(key, (Boolean) value);
            } else if (value instanceof String) {
                editor.putString(key, (String) value);
            } else if (value instanceof Integer) {
                editor.putInt(key, (Integer) value);
            } else if (value instanceof Long) {
                editor.putLong(key, (Long) value);
            } else if (value instanceof Float) {
                editor.putFloat(key, (Float) value);
            } else if (value instanceof Set) {
                Set<String> strings = new HashSet<>();
                for (Object item : (Set<?>) value) {
                    if (item != null) {
                        strings.add(String.valueOf(item));
                    }
                }
                editor.putStringSet(key, strings);
            } else {
                editor.putString(key, String.valueOf(value));
            }
        }
        return editor.commit();
    }

    private static boolean isPerAppPref(String name, SharedPreferences prefs) {
        if (prefs.contains("LocalEnabled")) {
            return true;
        }
        return false;
    }

    /** Existing preference files that belong to a target app. */
    private static Map<String, SharedPreferences> existingPerAppPrefs(Context context) {
        Map<String, SharedPreferences> found = new TreeMap<>();
        File dir = new File(context.getApplicationInfo().dataDir, "shared_prefs");
        File[] files = dir.listFiles();
        if (files == null) {
            return found;
        }
        String ownPackage = context.getPackageName();
        for (File file : files) {
            String fileName = file.getName();
            if (!fileName.endsWith(".xml")) {
                continue;
            }
            String name = fileName.substring(0, fileName.length() - 4);
            if (name.equals(GLOBAL_PREFS) || name.equals(META_PREFS)
                    || name.equals("PREF_UNIQUE_ID") || name.equals(ownPackage)) {
                continue;
            }
            SharedPreferences prefs = sharedPrefUtils.getSharedPreferences(context, name);
            if (isPerAppPref(name, prefs)) {
                found.put(name, prefs);
            }
        }
        return found;
    }

    /**
     * Union of per-app files and packages toggled in the global preferences.
     * This keeps enabled apps even if their local file was never created.
     */
    private static Map<String, SharedPreferences> collectPerAppPrefs(
            Context context, SharedPreferences global) {
        Map<String, SharedPreferences> perApp = existingPerAppPrefs(context);
        Map<String, ?> all = global.getAll();
        for (Map.Entry<String, ?> entry : all.entrySet()) {
            String key = entry.getKey();
            if (!key.contains(".") || key.equals(context.getPackageName())
                    || key.equals(GLOBAL_PREFS) || key.equals(META_PREFS)) {
                continue;
            }
            if (entry.getValue() instanceof Boolean && (Boolean) entry.getValue()
                    && !perApp.containsKey(key)) {
                perApp.put(key, sharedPrefUtils.getSharedPreferences(context, key));
            }
        }
        return new TreeMap<>(perApp);
    }

    static BackupInfo previewInfo(Context context) {
        SharedPreferences global = sharedPrefUtils.getSharedPreferences(context, GLOBAL_PREFS);
        Map<String, SharedPreferences> perApp = collectPerAppPrefs(context, global);
        BackupInfo info = new BackupInfo();
        info.createdAt = System.currentTimeMillis();
        info.createdAtText = formatDate(info.createdAt);
        info.appVersion = BuildConfig.VERSION_NAME;
        info.appVersionCode = BuildConfig.VERSION_CODE;
        info.globalCount = global.getAll().size();
        info.appCount = perApp.size();
        info.appPackages = perApp.keySet().toArray(new String[0]);
        info.hasSubscriptionKey = global.contains("SubscriptionKey");
        return info;
    }

    static String buildBackupJson(Context context) throws JSONException {
        SharedPreferences global = sharedPrefUtils.getSharedPreferences(context, GLOBAL_PREFS);
        Map<String, SharedPreferences> perApp = collectPerAppPrefs(context, global);
        long now = System.currentTimeMillis();

        JSONObject root = new JSONObject();
        root.put("format", FORMAT);
        root.put("schema", SCHEMA);
        root.put("createdAt", now);
        root.put("createdAtText", formatDate(now));
        root.put("appVersion", BuildConfig.VERSION_NAME);
        root.put("appVersionCode", BuildConfig.VERSION_CODE);
        root.put("global", encodePrefs(global.getAll()));

        JSONObject apps = new JSONObject();
        for (Map.Entry<String, SharedPreferences> entry : perApp.entrySet()) {
            apps.put(entry.getKey(), encodePrefs(entry.getValue().getAll()));
        }
        root.put("perApp", apps);
        return root.toString(2);
    }

    private static void validatePackageName(String packageName) throws JSONException {
        if (packageName == null || packageName.isEmpty()
                || packageName.contains("/") || packageName.contains("..")
                || !packageName.matches("[A-Za-z0-9_.]+")) {
            throw new JSONException("Invalid package name in backup: " + packageName);
        }
    }

    private static JSONObject validateRoot(String json) throws JSONException {
        JSONObject root = new JSONObject(json);
        if (!FORMAT.equals(root.optString("format", ""))) {
            throw new JSONException("Not an AllTrans backup file");
        }
        int schema = root.optInt("schema", -1);
        if (schema < 1 || schema > SCHEMA) {
            throw new JSONException("Unsupported backup schema: " + schema);
        }
        if (!(root.opt("global") instanceof JSONObject)) {
            throw new JSONException("Backup is missing global preferences");
        }
        if (root.has("perApp") && !(root.opt("perApp") instanceof JSONObject)) {
            throw new JSONException("Backup has invalid per-app preferences");
        }
        return root;
    }

    private static BackupInfo readInfo(JSONObject root) throws JSONException {
        BackupInfo info = new BackupInfo();
        info.createdAt = root.optLong("createdAt", 0L);
        info.createdAtText = root.optString("createdAtText", formatDate(info.createdAt));
        info.appVersion = root.optString("appVersion", "?");
        info.appVersionCode = root.optInt("appVersionCode", 0);
        JSONObject global = root.getJSONObject("global");
        decodePrefs(global);
        info.globalCount = global.length();
        info.hasSubscriptionKey = global.has("SubscriptionKey");

        JSONObject apps = root.optJSONObject("perApp");
        if (apps == null) {
            apps = new JSONObject();
        }
        List<String> packages = new ArrayList<>();
        Iterator<String> keys = apps.keys();
        while (keys.hasNext()) {
            String packageName = keys.next();
            validatePackageName(packageName);
            JSONObject appPrefs = apps.optJSONObject(packageName);
            if (appPrefs == null) {
                throw new JSONException("Invalid preferences for " + packageName);
            }
            decodePrefs(appPrefs);
            packages.add(packageName);
        }
        Collections.sort(packages);
        info.appPackages = packages.toArray(new String[0]);
        info.appCount = packages.size();
        return info;
    }

    static BackupInfo inspectBackupJson(String json) throws JSONException {
        JSONObject root = validateRoot(json);
        return readInfo(root);
    }

    static RestoreResult restoreBackupJson(Context context, String json) throws Exception {
        JSONObject root = validateRoot(json);
        BackupInfo info = readInfo(root);
        Map<String, Object> globalValues = decodePrefs(root.getJSONObject("global"));

        JSONObject apps = root.optJSONObject("perApp");
        Map<String, Map<String, Object>> perAppValues = new LinkedHashMap<>();
        if (apps != null) {
            Iterator<String> keys = apps.keys();
            while (keys.hasNext()) {
                String packageName = keys.next();
                validatePackageName(packageName);
                perAppValues.put(packageName, decodePrefs(apps.getJSONObject(packageName)));
            }
        }

        Map<String, SharedPreferences> existingPerApp = existingPerAppPrefs(context);

        SharedPreferences global = sharedPrefUtils.getSharedPreferences(context, GLOBAL_PREFS);
        if (!writePrefs(global, globalValues)) {
            throw new IOException("Could not write global preferences");
        }
        if (!globalValues.containsKey("AzureRegion")) {
            global.edit().putString("AzureRegion", "westus3").commit();
        }

        for (Map.Entry<String, Map<String, Object>> entry : perAppValues.entrySet()) {
            SharedPreferences prefs =
                    sharedPrefUtils.getSharedPreferences(context, entry.getKey());
            if (!writePrefs(prefs, entry.getValue())) {
                throw new IOException("Could not write preferences for " + entry.getKey());
            }
            sharedPrefUtils.makeWorldReadable(context, entry.getKey());
        }

        for (String name : existingPerApp.keySet()) {
            if (!perAppValues.containsKey(name)) {
                sharedPrefUtils.getSharedPreferences(context, name).edit().clear().commit();
                sharedPrefUtils.makeWorldReadable(context, name);
            }
        }

        sharedPrefUtils.makeWorldReadable(context, GLOBAL_PREFS);
        meta(context).edit()
                .putLong("last_restore_at", System.currentTimeMillis())
                .putString("last_restore_version", info.appVersion)
                .commit();

        RestoreResult result = new RestoreResult();
        result.globalCount = info.globalCount;
        result.appCount = info.appCount;
        result.backupVersion = info.appVersion;
        result.backupDate = info.createdAtText;
        return result;
    }

    static void recordBackup(Context context, BackupInfo info) {
        meta(context).edit()
                .putLong("last_backup_at", System.currentTimeMillis())
                .putString("last_backup_version", BuildConfig.VERSION_NAME)
                .putInt("last_backup_apps", info.appCount)
                .commit();
    }
}
