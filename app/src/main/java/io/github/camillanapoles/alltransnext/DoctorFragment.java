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

package io.github.camillanapoles.alltransnext;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.Toast;

import androidx.annotation.NonNull;
import androidx.appcompat.app.AlertDialog;
import androidx.preference.Preference;
import androidx.preference.PreferenceCategory;
import androidx.preference.PreferenceFragmentCompat;
import androidx.preference.PreferenceManager;
import androidx.preference.PreferenceScreen;

import com.google.android.material.dialog.MaterialAlertDialogBuilder;
import com.google.mlkit.nl.translate.Translation;
import com.google.mlkit.nl.translate.Translator;
import com.google.mlkit.nl.translate.TranslatorOptions;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okhttp3.ResponseBody;

/**
 * In-app diagnostic screen. Every check reports the observed value or error
 * and, when it cannot be satisfied automatically, the in-app action and/or the
 * exact Termux command needed to fix or verify it. Secret values are never
 * included in a check, a dialog or the copied report.
 */
public class DoctorFragment extends PreferenceFragmentCompat {

    private static final String GROUP_SYSTEM = "system";
    private static final String GROUP_MODULE = "module";
    private static final String GROUP_PROVIDER = "provider";
    private static final String GROUP_TARGET = "target";
    private static final String GROUP_BACKUP = "backup";

    private static final String VECTOR_CLI = "/data/adb/lspd/cli";
    private static final String MODULE_PACKAGE = "io.github.camillanapoles.alltransnext";
    private static final String AZURE_TEST_TEXT = "Olá";
    private static final MediaType JSON_MEDIA_TYPE =
            MediaType.parse("application/json; charset=UTF-8");
    private static final byte[] COMPOSE_UI_MARKER =
            "Landroidx/compose/ui/platform/AndroidComposeView;".getBytes(StandardCharsets.US_ASCII);

    private enum Status {PASS, WARN, FAIL, RUNNING}

    private static class Check {
        final String groupKey;
        final int groupTitleRes;
        final String title;
        Status status;
        String detail;
        String fix = "";
        String termux = "";

        Check(String groupKey, int groupTitleRes, String title, Status status, String detail) {
            this.groupKey = groupKey;
            this.groupTitleRes = groupTitleRes;
            this.title = title;
            this.status = status;
            this.detail = detail;
        }

        Check withFix(String fix, String termux) {
            this.fix = fix == null ? "" : fix;
            this.termux = termux == null ? "" : termux;
            return this;
        }
    }

    private static class AppEntry {
        String label;
        String packageName;
        boolean enabled;
    }

    private final List<Check> checks = new ArrayList<>();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    private Preference summaryPreference;
    private Preference targetPreference;
    private Preference openTargetPreference;
    private Check liveTestCheck;
    private int auditGeneration = 0;
    private boolean started = false;
    private long lastRunAt = 0L;
    private String currentTargetPackage = "";
    private String currentTargetLabel = "";
    private String currentTargetVersion = "";
    private boolean targetInstalled = false;

    private static final String SYMBOL_PASS = "\u2713";
    private static final String SYMBOL_FAIL = "\u2717";
    private static final String SYMBOL_WARN = "\u26A0";
    private static final String SYMBOL_RUNNING = "\u2026";

    @Override
    public void onCreatePreferences(Bundle savedInstanceState, String rootKey) {
        PreferenceManager preferenceManager = getPreferenceManager();
        sharedPrefUtils.setWorldReadableMode(preferenceManager);
        preferenceManager.setSharedPreferencesName(BackupManager.META_PREFS);
        addPreferencesFromResource(R.xml.doctor_prefs);

        summaryPreference = findPreference("DoctorSummary");
        targetPreference = findPreference("DoctorTargetApp");
        openTargetPreference = findPreference("DoctorOpenTarget");

        Preference rerunPreference = findPreference("DoctorRerun");
        if (rerunPreference != null) {
            rerunPreference.setOnPreferenceClickListener(preference -> {
                runAudit();
                return true;
            });
        }
        if (targetPreference != null) {
            targetPreference.setOnPreferenceClickListener(preference -> {
                showAppPicker();
                return true;
            });
        }
        if (openTargetPreference != null) {
            openTargetPreference.setOnPreferenceClickListener(preference -> {
                showTargetTestDialog();
                return true;
            });
        }
        Preference copyReportPreference = findPreference("DoctorCopyReport");
        if (copyReportPreference != null) {
            copyReportPreference.setOnPreferenceClickListener(preference -> {
                copyToClipboard(getString(R.string.doctor_report_clip_label), buildReport());
                return true;
            });
        }
    }

    @Override
    public void onResume() {
        super.onResume();
        if (getActivity() instanceof MainActivity) {
            ((MainActivity) getActivity()).setToolbarTitle(getString(R.string.doctor_title));
        }
        if (!started) {
            started = true;
            runAudit();
        }
    }

    private Check addCheck(String groupKey, int groupTitleRes, String title,
                           Status status, String detail) {
        Check check = new Check(groupKey, groupTitleRes, title, status, detail);
        checks.add(check);
        return check;
    }

    private void runAudit() {
        Context context = getContext();
        if (context == null) {
            return;
        }
        final int generation = ++auditGeneration;
        checks.clear();
        liveTestCheck = null;
        currentTargetPackage = "";
        currentTargetLabel = "";
        currentTargetVersion = "";
        targetInstalled = false;
        lastRunAt = System.currentTimeMillis();

        SharedPreferences prefs = sharedPrefUtils.getSharedPreferences(
                context, BackupManager.GLOBAL_PREFS);

        buildSystemChecks(context);
        buildModuleChecks(context, prefs);
        buildProviderChecks(context, prefs, generation);
        buildTargetChecks(context, prefs);
        buildBackupChecks(context);
        render();
    }

    // ---------------------------------------------------------------------
    // System & framework group
    // ---------------------------------------------------------------------

    private void buildSystemChecks(Context context) {
        String abi = Build.SUPPORTED_ABIS.length > 0 ? Build.SUPPORTED_ABIS[0] : "?";
        String pageSize = "?";
        try {
            long size = Os.sysconf(OsConstants._SC_PAGESIZE);
            if (size > 0) {
                pageSize = (size / 1024) + " KB";
            }
        } catch (Throwable ignored) {
        }
        boolean androidSupported = Build.VERSION.SDK_INT >= 21;
        addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                getString(R.string.doctor_check_android_title),
                androidSupported ? Status.PASS : Status.FAIL,
                androidSupported
                        ? getString(R.string.doctor_check_android_detail,
                        Build.VERSION.RELEASE, Build.VERSION.SDK_INT, abi, pageSize)
                        : getString(R.string.doctor_check_android_unsupported,
                        Build.VERSION.SDK_INT));

        PackageManager pm = context.getPackageManager();
        String[][] managers = {
                {"com.rifsxd.ksunext", "KernelSU Next"},
                {"me.weishu.kernelsu", "KernelSU"},
                {"com.topjohnwu.magisk", "Magisk"},
                {"me.bmax.apatch", "APatch"},
                {"org.matrix.vector.manager", "Vector"},
                {"org.lsposed.manager", "LSPosed"}
        };
        List<String> foundManagers = new ArrayList<>();
        for (String[] manager : managers) {
            if (isPackageInstalled(pm, manager[0])) {
                foundManagers.add(manager[1]);
            }
        }
        if (foundManagers.isEmpty()) {
            Check managerCheck = addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                    getString(R.string.doctor_check_root_title),
                    Status.WARN, getString(R.string.doctor_check_root_none));
            managerCheck.withFix(getString(R.string.doctor_fix_root_none),
                    getString(R.string.doctor_termux_root_check));
        } else {
            addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                    getString(R.string.doctor_check_root_title),
                    Status.PASS,
                    getString(R.string.doctor_check_root_found,
                            joinStrings(foundManagers, ", ")));
        }

        if (isPackageInstalled(pm, "com.termux")) {
            addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                    getString(R.string.doctor_check_termux_title),
                    Status.PASS, getString(R.string.doctor_check_termux_ok));
        } else {
            Check termuxCheck = addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                    getString(R.string.doctor_check_termux_title),
                    Status.WARN, getString(R.string.doctor_check_termux_missing));
            termuxCheck.withFix(getString(R.string.doctor_fix_termux_missing), "");
        }

        boolean bridgeActive = utils.isExpModuleActive(context);
        if (bridgeActive) {
            addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                    getString(R.string.doctor_check_bridge_title),
                    Status.PASS, getString(R.string.doctor_check_bridge_ok));
        } else {
            Check bridgeCheck = addCheck(GROUP_SYSTEM, R.string.doctor_group_system,
                    getString(R.string.doctor_check_bridge_title),
                    Status.WARN, getString(R.string.doctor_check_bridge_unavailable));
            bridgeCheck.withFix(getString(R.string.doctor_fix_bridge_unavailable),
                    getString(R.string.doctor_cmd_framework_status));
        }
    }

    private static boolean isPackageInstalled(PackageManager pm, String packageName) {
        try {
            pm.getPackageInfo(packageName, 0);
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    // ---------------------------------------------------------------------
    // AllTrans module group
    // ---------------------------------------------------------------------

    private void buildModuleChecks(Context context, SharedPreferences prefs) {
        try {
            ApplicationInfo appInfo = context.getPackageManager().getApplicationInfo(
                    context.getPackageName(), PackageManager.GET_META_DATA);
            Bundle meta = appInfo.metaData;
            boolean hasModuleMeta = meta != null && meta.getBoolean("xposedmodule", false);
            boolean hasSharedPrefsMeta = meta != null
                    && meta.getBoolean("xposedsharedprefs", false);
            if (hasModuleMeta && hasSharedPrefsMeta) {
                addCheck(GROUP_MODULE, R.string.doctor_group_module,
                        getString(R.string.doctor_check_version_title),
                        Status.PASS,
                        getString(R.string.doctor_check_version_ok,
                                BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE,
                                appInfo.targetSdkVersion));
            } else {
                Check versionCheck = addCheck(GROUP_MODULE, R.string.doctor_group_module,
                        getString(R.string.doctor_check_version_title),
                        Status.FAIL, getString(R.string.doctor_check_version_bad));
                versionCheck.withFix(getString(R.string.doctor_fix_version_bad),
                        getString(R.string.doctor_termux_version_check));
            }
        } catch (Throwable e) {
            Check versionCheck = addCheck(GROUP_MODULE, R.string.doctor_group_module,
                    getString(R.string.doctor_check_version_title),
                    Status.FAIL, getString(R.string.doctor_check_version_bad));
            versionCheck.withFix(getString(R.string.doctor_fix_version_bad),
                    getString(R.string.doctor_termux_version_check));
        }

        boolean enabled = prefs.getBoolean("Enabled", true);
        Check enabledCheck = addCheck(GROUP_MODULE, R.string.doctor_group_module,
                getString(R.string.doctor_check_enabled_title),
                enabled ? Status.PASS : Status.FAIL,
                enabled ? getString(R.string.doctor_check_enabled_ok)
                        : getString(R.string.doctor_check_enabled_off));
        if (!enabled) {
            enabledCheck.withFix(getString(R.string.doctor_fix_enabled_off), "");
        }

        File prefsDir = new File(context.getApplicationInfo().dataDir, "shared_prefs");
        File globalPrefsFile = new File(prefsDir, BackupManager.GLOBAL_PREFS + ".xml");
        if (!globalPrefsFile.exists()) {
            addCheck(GROUP_MODULE, R.string.doctor_group_module,
                    getString(R.string.doctor_check_prefs_title),
                    Status.PASS, getString(R.string.doctor_check_prefs_missing));
        } else {
            String fileMode = "?";
            String dirMode = "?";
            boolean readable = false;
            try {
                StructStat fileStat = Os.stat(globalPrefsFile.getAbsolutePath());
                StructStat dirStat = Os.stat(prefsDir.getAbsolutePath());
                fileMode = String.format(Locale.US, "%04o", fileStat.st_mode & 0777);
                dirMode = String.format(Locale.US, "%04o", dirStat.st_mode & 0777);
                boolean fileWorldReadable =
                        (fileStat.st_mode & OsConstants.S_IROTH) != 0;
                boolean dirWorldTraversable =
                        (dirStat.st_mode & OsConstants.S_IXOTH) != 0;
                readable = fileWorldReadable && dirWorldTraversable;
            } catch (Throwable ignored) {
            }
            if (readable) {
                addCheck(GROUP_MODULE, R.string.doctor_group_module,
                        getString(R.string.doctor_check_prefs_title),
                        Status.PASS, getString(R.string.doctor_check_prefs_ok));
            } else {
                Check prefsCheck = addCheck(GROUP_MODULE, R.string.doctor_group_module,
                        getString(R.string.doctor_check_prefs_title),
                        Status.FAIL,
                        getString(R.string.doctor_check_prefs_bad, fileMode, dirMode));
                prefsCheck.withFix(getString(R.string.doctor_fix_prefs_bad),
                        getString(R.string.doctor_cmd_prefs_permissions));
            }
        }

        boolean debug = prefs.getBoolean("Debug", false);
        addCheck(GROUP_MODULE, R.string.doctor_group_module,
                getString(R.string.doctor_check_debug_title),
                Status.PASS,
                debug ? getString(R.string.doctor_check_debug_on)
                        : getString(R.string.doctor_check_debug_off));

        boolean bridgeActive = utils.isExpModuleActive(context);
        if (bridgeActive) {
            List<String> scoped = utils.getExpApps(context);
            List<String> missing = new ArrayList<>();
            if (!scoped.contains("android")) {
                missing.add("android");
            }
            if (!scoped.contains("com.android.providers.settings")) {
                missing.add("com.android.providers.settings");
            }
            if (missing.isEmpty()) {
                addCheck(GROUP_MODULE, R.string.doctor_group_module,
                        getString(R.string.doctor_check_framework_title),
                        Status.PASS, getString(R.string.doctor_check_framework_ok));
            } else {
                Check scopeCheck = addCheck(GROUP_MODULE, R.string.doctor_group_module,
                        getString(R.string.doctor_check_framework_title),
                        Status.FAIL,
                        getString(R.string.doctor_check_framework_missing,
                                joinStrings(missing, ", ")));
                scopeCheck.withFix(getString(R.string.doctor_fix_framework),
                        getString(R.string.doctor_cmd_framework_verify_fix));
            }
        } else {
            Check scopeCheck = addCheck(GROUP_MODULE, R.string.doctor_group_module,
                    getString(R.string.doctor_check_framework_title),
                    Status.WARN, getString(R.string.doctor_check_framework_unknown));
            scopeCheck.withFix(getString(R.string.doctor_fix_framework),
                    getString(R.string.doctor_cmd_framework_verify_fix));
        }
    }

    // ---------------------------------------------------------------------
    // Translation service group
    // ---------------------------------------------------------------------

    private boolean isMissingKey(String key) {
        if (key == null) {
            return true;
        }
        String trimmed = key.trim();
        return trimmed.isEmpty()
                || trimmed.equals(getString(R.string.subKey_defaultValue))
                || trimmed.startsWith("Enter ")
                || trimmed.startsWith("Insira ");
    }

    private void buildProviderChecks(Context context, SharedPreferences prefs,
                                     final int generation) {
        String provider = prefs.getString("TranslatorProvider", "g");
        if (provider == null) {
            provider = "g";
        }
        String providerLabel;
        boolean providerValid = true;
        switch (provider) {
            case "g":
                providerLabel = getString(R.string.doctor_provider_google_label);
                break;
            case "m":
                providerLabel = getString(R.string.doctor_provider_microsoft_label);
                break;
            case "y":
                providerLabel = getString(R.string.doctor_provider_yandex_label);
                break;
            default:
                providerLabel = provider;
                providerValid = false;
                break;
        }
        Check providerCheck = addCheck(GROUP_PROVIDER, R.string.doctor_group_provider,
                getString(R.string.doctor_check_provider_title),
                providerValid ? Status.PASS : Status.FAIL,
                providerValid
                        ? getString(R.string.doctor_check_provider_ok, provider, providerLabel)
                        : getString(R.string.doctor_check_provider_bad, provider));
        if (!providerValid) {
            providerCheck.withFix(getString(R.string.doctor_fix_provider_bad), "");
        }

        String key = prefs.getString("SubscriptionKey", "");
        boolean hasKey = !isMissingKey(key);
        String region = prefs.getString("AzureRegion", "");
        if (region == null) {
            region = "";
        }
        region = region.trim();
        String from = prefs.getString("TranslateFromLanguage", "auto");
        if (from == null || from.trim().isEmpty()) {
            from = "auto";
        }
        from = from.trim();
        String to = prefs.getString("TranslateToLanguage", "en");
        if (to == null || to.trim().isEmpty()) {
            to = "en";
        }
        to = to.trim();

        boolean canProbe = providerValid;
        if ("m".equals(provider)) {
            Check keyCheck = addCheck(GROUP_PROVIDER, R.string.doctor_group_provider,
                    getString(R.string.doctor_check_key_title),
                    hasKey ? Status.PASS : Status.FAIL,
                    hasKey ? getString(R.string.doctor_check_key_ok, providerLabel)
                            : getString(R.string.doctor_check_key_missing, providerLabel));
            if (!hasKey) {
                keyCheck.withFix(getString(R.string.doctor_fix_key_missing), "");
                canProbe = false;
            }
            boolean regionBlank = region.isEmpty();
            boolean regionValid = regionBlank || region.matches("[a-z0-9]+");
            Check regionCheck = addCheck(GROUP_PROVIDER, R.string.doctor_group_provider,
                    getString(R.string.doctor_check_region_title),
                    regionValid ? Status.PASS : Status.FAIL,
                    regionBlank ? getString(R.string.doctor_check_region_global)
                            : regionValid ? getString(R.string.doctor_check_region_ok, region)
                            : getString(R.string.doctor_check_region_bad, region));
            if (!regionValid) {
                regionCheck.withFix(getString(R.string.doctor_fix_region_bad), "");
                canProbe = false;
            }
        } else if ("y".equals(provider)) {
            Check keyCheck = addCheck(GROUP_PROVIDER, R.string.doctor_group_provider,
                    getString(R.string.doctor_check_key_title),
                    hasKey ? Status.PASS : Status.FAIL,
                    hasKey ? getString(R.string.doctor_check_key_ok, providerLabel)
                            : getString(R.string.doctor_check_key_missing, providerLabel));
            if (!hasKey) {
                keyCheck.withFix(getString(R.string.doctor_fix_key_missing), "");
                canProbe = false;
            }
        }

        liveTestCheck = new Check(GROUP_PROVIDER, R.string.doctor_group_provider,
                getString(R.string.doctor_check_live_title), Status.RUNNING,
                getString(R.string.doctor_check_live_running));
        checks.add(liveTestCheck);

        if (!canProbe) {
            liveTestCheck.status = Status.FAIL;
            liveTestCheck.detail = getString(R.string.doctor_check_live_skipped);
            if (!providerValid) {
                liveTestCheck.fix = getString(R.string.doctor_fix_provider_bad);
            } else if ("m".equals(provider)) {
                liveTestCheck.fix = getString(R.string.doctor_fix_probe_azure);
            } else {
                liveTestCheck.fix = getString(R.string.doctor_fix_probe_yandex);
            }
            return;
        }

        if ("m".equals(provider)) {
            probeAzure(context, generation, key.trim(), region, from, to);
        } else if ("y".equals(provider)) {
            probeYandex(context, generation, key.trim(), from, to);
        } else {
            probeGoogle(context, generation, from, to);
        }
    }

    private void probeAzure(Context context, final int generation, final String key,
                            final String region, final String from, final String to) {
        final Context appContext = context.getApplicationContext();
        String sample;
        if (!"auto".equalsIgnoreCase(from) && !from.isEmpty()) {
            sample = from.toLowerCase(Locale.ROOT).startsWith("en") ? "Hello" : AZURE_TEST_TEXT;
        } else {
            sample = to.toLowerCase(Locale.ROOT).startsWith("pt") ? "Hello" : AZURE_TEST_TEXT;
        }
        final String sampleText = sample;

        String bodyJson;
        try {
            bodyJson = new JSONArray()
                    .put(new JSONObject().put("Text", sampleText)).toString();
        } catch (Throwable e) {
            finishLiveTest(generation, Status.FAIL,
                    appContext.getString(R.string.doctor_probe_http_failed, 0,
                            String.valueOf(e.getMessage())),
                    appContext.getString(R.string.doctor_fix_probe_azure), "");
            return;
        }

        StringBuilder url = new StringBuilder(
                "https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&to=")
                .append(Uri.encode(to));
        if (!"auto".equalsIgnoreCase(from) && !from.isEmpty()) {
            url.append("&from=").append(Uri.encode(from));
        }

        Request.Builder builder = new Request.Builder()
                .url(url.toString())
                .post(RequestBody.create(bodyJson, JSON_MEDIA_TYPE))
                .addHeader("Ocp-Apim-Subscription-Key", key)
                .addHeader("Content-Type", "application/json; charset=UTF-8");
        if (!region.isEmpty()) {
            builder.addHeader("Ocp-Apim-Subscription-Region", region);
        }

        OkHttpClient client = new OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(20, TimeUnit.SECONDS)
                .build();
        client.newCall(builder.build()).enqueue(new Callback() {
            @Override
            public void onFailure(@NonNull Call call, @NonNull java.io.IOException e) {
                String reason = e.getMessage() == null
                        ? e.getClass().getSimpleName() : e.getMessage();
                reason = sanitize(reason, key);
                String termux = "ping -c 1 api.cognitive.microsofttranslator.com\n"
                        + appContext.getString(R.string.doctor_cmd_logcat);
                finishLiveTest(generation, Status.FAIL,
                        appContext.getString(R.string.doctor_probe_network, reason),
                        appContext.getString(R.string.doctor_fix_probe_azure), termux);
            }

            @Override
            public void onResponse(@NonNull Call call, @NonNull Response response) {
                final int code = response.code();
                final String body = readResponseBody(response);
                if (code == 200) {
                    String translated = sampleText;
                    try {
                        translated = new JSONArray(body).getJSONObject(0)
                                .getJSONArray("translations").getJSONObject(0)
                                .getString("text");
                    } catch (Throwable ignored) {
                    }
                    finishLiveTest(generation, Status.PASS,
                            appContext.getString(R.string.doctor_probe_ok,
                                    sampleText, translated),
                            "",
                            appContext.getString(R.string.doctor_cmd_logcat));
                    return;
                }
                String detail;
                if (code == 401) {
                    detail = appContext.getString(R.string.doctor_probe_azure_401);
                } else if (code == 403) {
                    detail = appContext.getString(R.string.doctor_probe_403);
                } else if (code == 404) {
                    detail = appContext.getString(R.string.doctor_probe_404);
                } else {
                    String safeBody = sanitize(body, key);
                    detail = appContext.getString(R.string.doctor_probe_http_failed, code,
                            safeBody.isEmpty()
                                    ? appContext.getString(R.string.doctor_probe_empty_body)
                                    : safeBody);
                }
                String termux = buildAzureCurlCommand(from, to, region, sampleText)
                        + "\n" + appContext.getString(R.string.doctor_cmd_logcat);
                finishLiveTest(generation, Status.FAIL, detail,
                        appContext.getString(R.string.doctor_fix_probe_azure), termux);
            }
        });
    }

    private void probeYandex(Context context, final int generation, final String key,
                             final String from, final String to) {
        final Context appContext = context.getApplicationContext();
        final String sampleText = AZURE_TEST_TEXT;
        final String lang = ("auto".equalsIgnoreCase(from) || from.isEmpty())
                ? to : from + "-" + to;
        String url = "https://translate.yandex.net/api/v1.5/tr/translate?key="
                + Uri.encode(key) + "&text=" + Uri.encode(sampleText)
                + "&lang=" + Uri.encode(lang);
        Request request = new Request.Builder().url(url).get().build();
        OkHttpClient client = new OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(20, TimeUnit.SECONDS)
                .build();
        client.newCall(request).enqueue(new Callback() {
            @Override
            public void onFailure(@NonNull Call call, @NonNull java.io.IOException e) {
                String reason = e.getMessage() == null
                        ? e.getClass().getSimpleName() : e.getMessage();
                reason = sanitize(reason, key);
                String termux = "ping -c 1 translate.yandex.net\n"
                        + appContext.getString(R.string.doctor_cmd_logcat);
                finishLiveTest(generation, Status.FAIL,
                        appContext.getString(R.string.doctor_probe_network, reason),
                        appContext.getString(R.string.doctor_fix_probe_yandex), termux);
            }

            @Override
            public void onResponse(@NonNull Call call, @NonNull Response response) {
                final int code = response.code();
                final String body = readResponseBody(response);
                if (code == 200) {
                    String translated = sampleText;
                    try {
                        int start = body.indexOf("<text>");
                        int end = body.lastIndexOf("</text>");
                        if (start >= 0 && end > start) {
                            translated = body.substring(start + 6, end);
                        }
                    } catch (Throwable ignored) {
                    }
                    finishLiveTest(generation, Status.PASS,
                            appContext.getString(R.string.doctor_probe_ok,
                                    sampleText, translated),
                            "",
                            appContext.getString(R.string.doctor_cmd_logcat));
                    return;
                }
                String safeBody = sanitize(body, key);
                String detail = appContext.getString(R.string.doctor_probe_http_failed, code,
                        safeBody.isEmpty()
                                ? appContext.getString(R.string.doctor_probe_empty_body)
                                : safeBody);
                String termux = buildYandexCurlCommand(lang)
                        + "\n" + appContext.getString(R.string.doctor_cmd_logcat);
                finishLiveTest(generation, Status.FAIL, detail,
                        appContext.getString(R.string.doctor_fix_probe_yandex), termux);
            }
        });
    }

    private void probeGoogle(Context context, final int generation,
                             String from, String to) {
        final Context appContext = context.getApplicationContext();
        String testFrom = from;
        String testTo = to;
        if (testFrom.isEmpty() || "auto".equalsIgnoreCase(testFrom)
                || testFrom.equals(testTo)) {
            testFrom = "en".equals(testTo) ? "pt" : "en";
        }
        if (testFrom.equals(testTo)) {
            testTo = "en".equals(testFrom) ? "pt" : "en";
        }
        final String fFrom = testFrom;
        final String fTo = testTo;
        final String sampleText = "en".equals(fFrom) ? "Hello" : AZURE_TEST_TEXT;
        final Translator translator;
        try {
            TranslatorOptions options = new TranslatorOptions.Builder()
                    .setSourceLanguage(fFrom)
                    .setTargetLanguage(fTo)
                    .build();
            translator = Translation.getClient(options);
        } catch (Throwable e) {
            finishLiveTest(generation, Status.FAIL,
                    appContext.getString(R.string.doctor_probe_google_fail,
                            safeErrorMessage(e)),
                    appContext.getString(R.string.doctor_fix_probe_google),
                    appContext.getString(R.string.doctor_cmd_logcat));
            return;
        }

        translator.downloadModelIfNeeded()
                .addOnSuccessListener(unused -> translator.translate(sampleText)
                        .addOnSuccessListener(translated -> {
                            finishLiveTest(generation, Status.PASS,
                                    appContext.getString(R.string.doctor_probe_google_ok,
                                            sampleText, String.valueOf(translated), fFrom, fTo),
                                    "",
                                    appContext.getString(R.string.doctor_cmd_logcat));
                            closeTranslator(translator);
                        })
                        .addOnFailureListener(e -> {
                            finishLiveTest(generation, Status.FAIL,
                                    appContext.getString(R.string.doctor_probe_google_fail,
                                            safeErrorMessage(e)),
                                    appContext.getString(R.string.doctor_fix_probe_google),
                                    appContext.getString(R.string.doctor_cmd_logcat));
                            closeTranslator(translator);
                        }))
                .addOnFailureListener(e -> {
                    finishLiveTest(generation, Status.FAIL,
                            appContext.getString(R.string.doctor_probe_google_fail,
                                    safeErrorMessage(e)),
                            appContext.getString(R.string.doctor_fix_probe_google),
                            appContext.getString(R.string.doctor_cmd_logcat));
                    closeTranslator(translator);
                });
    }

    private static void closeTranslator(Translator translator) {
        try {
            translator.close();
        } catch (Throwable ignored) {
        }
    }

    private static String safeErrorMessage(Throwable e) {
        if (e == null) {
            return "unknown error";
        }
        String message = e.getMessage();
        return message == null || message.trim().isEmpty()
                ? e.getClass().getSimpleName() : message;
    }

    private static String readResponseBody(Response response) {
        String body = "";
        try {
            ResponseBody responseBody = response.body();
            if (responseBody != null) {
                body = responseBody.string();
            }
        } catch (Throwable ignored) {
        } finally {
            response.close();
        }
        return body;
    }

    private static String sanitize(String value, String secret) {
        if (value == null) {
            return "";
        }
        String result = value;
        if (secret != null && !secret.isEmpty()) {
            result = result.replace(secret, "***");
        }
        result = result.trim();
        if (result.length() > 300) {
            result = result.substring(0, 300) + "…";
        }
        return result;
    }

    private static String buildAzureCurlCommand(String from, String to,
                                                String region, String sample) {
        String safeTo = Uri.encode(to == null || to.isEmpty() ? "en" : to);
        StringBuilder cmd = new StringBuilder();
        cmd.append("export AZURE_KEY='SUA_CHAVE_AQUI'; curl -sS -X POST ");
        cmd.append("'https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&to=")
                .append(safeTo);
        if (from != null && !from.isEmpty() && !"auto".equalsIgnoreCase(from)) {
            cmd.append("&from=").append(Uri.encode(from));
        }
        cmd.append("' -H \"Ocp-Apim-Subscription-Key: $AZURE_KEY\"");
        if (region != null && !region.isEmpty()) {
            String safeRegion = region.matches("[a-z0-9]+") ? region : "SUA_REGIAO";
            cmd.append(" -H \"Ocp-Apim-Subscription-Region: ").append(safeRegion)
                    .append("\"");
        }
        cmd.append(" -H 'Content-Type: application/json' -d '[{\"Text\":\"")
                .append(sample)
                .append("\"}]' -w '\\nHTTP %{http_code}\\n'");
        return cmd.toString();
    }

    private static String buildYandexCurlCommand(String lang) {
        String safeLang = Uri.encode(lang == null || lang.isEmpty() ? "en" : lang);
        return "export YANDEX_KEY='SUA_CHAVE_AQUI'; curl -sS "
                + "\"https://translate.yandex.net/api/v1.5/tr/translate?key=$YANDEX_KEY"
                + "&text=Ol%C3%A1&lang=" + safeLang
                + "\" -w '\\nHTTP %{http_code}\\n'";
    }

    private void finishLiveTest(final int generation, final Status status,
                                final String detail, final String fix,
                                final String termux) {
        mainHandler.post(() -> {
            if (generation != auditGeneration || liveTestCheck == null || !isAdded()) {
                return;
            }
            liveTestCheck.status = status;
            liveTestCheck.detail = detail == null ? "" : detail;
            liveTestCheck.fix = fix == null ? "" : fix;
            liveTestCheck.termux = termux == null ? "" : termux;
            render();
        });
    }

    // ---------------------------------------------------------------------
    // Target app group
    // ---------------------------------------------------------------------

    private static List<String> collectEnabledPackages(SharedPreferences prefs) {
        List<String> result = new ArrayList<>();
        for (Map.Entry<String, ?> entry : prefs.getAll().entrySet()) {
            String key = entry.getKey();
            if (key == null || !key.contains(".")) {
                continue;
            }
            if (entry.getValue() instanceof Boolean && (Boolean) entry.getValue()) {
                result.add(key);
            }
        }
        Collections.sort(result, String.CASE_INSENSITIVE_ORDER);
        return result;
    }

    private void buildTargetChecks(Context context, SharedPreferences prefs) {
        PackageManager pm = context.getPackageManager();
        String targetPkg = BackupManager.getTargetPackage(context);
        ApplicationInfo targetInfo = null;
        PackageInfo targetPkgInfo = null;

        if (targetPkg == null || targetPkg.isEmpty()) {
            for (String candidate : collectEnabledPackages(prefs)) {
                if (isPackageInstalled(pm, candidate)) {
                    targetPkg = candidate;
                    BackupManager.setTargetPackage(context, candidate);
                    break;
                }
            }
        }
        if (targetPkg != null && !targetPkg.isEmpty()) {
            try {
                targetInfo = pm.getApplicationInfo(targetPkg, 0);
                targetPkgInfo = pm.getPackageInfo(targetPkg, 0);
            } catch (Throwable ignored) {
                targetInfo = null;
                targetPkgInfo = null;
            }
        }

        if (targetPkg == null || targetPkg.isEmpty()) {
            Check targetCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_installed_title),
                    Status.FAIL, getString(R.string.doctor_check_target_none));
            targetCheck.withFix(getString(R.string.doctor_fix_target_none), "");
        } else {
            currentTargetPackage = targetPkg;
            if (targetInfo == null) {
                Check installedCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                        getString(R.string.doctor_check_target_installed_title),
                        Status.FAIL, getString(R.string.doctor_check_target_missing, targetPkg));
                installedCheck.withFix(getString(R.string.doctor_fix_target_missing), "");
            } else {
                targetInstalled = true;
                currentTargetLabel = String.valueOf(pm.getApplicationLabel(targetInfo));
                String version = targetPkgInfo != null && targetPkgInfo.versionName != null
                        ? targetPkgInfo.versionName : "?";
                currentTargetVersion = version;
                addCheck(GROUP_TARGET, R.string.doctor_group_target,
                        getString(R.string.doctor_check_target_installed_title),
                        Status.PASS,
                        getString(R.string.doctor_check_target_installed_ok,
                                currentTargetLabel, targetPkg, version));

                boolean enabledInApp = prefs.getBoolean(targetPkg, false);
                Check enabledCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                        getString(R.string.doctor_check_target_enabled_title),
                        enabledInApp ? Status.PASS : Status.FAIL,
                        enabledInApp
                                ? getString(R.string.doctor_check_target_enabled_ok, targetPkg)
                                : getString(R.string.doctor_check_target_enabled_off, targetPkg));
                if (!enabledInApp) {
                    enabledCheck.withFix(
                            getString(R.string.doctor_fix_target_enabled_off, targetPkg), "");
                }

                buildTargetLocalPrefsCheck(context, pm, targetPkg, enabledInApp);
                buildTargetScopeCheck(context, targetPkg);
                buildTargetComposeCheck(pm, targetPkg);
            }
        }

        List<String> enabledPackages = collectEnabledPackages(prefs);
        if (enabledPackages.isEmpty()) {
            Check appsCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_enabled_apps_title),
                    Status.FAIL, getString(R.string.doctor_check_enabled_apps_none));
            appsCheck.withFix(getString(R.string.doctor_fix_enabled_apps_none), "");
        } else {
            List<String> shortNames = new ArrayList<>();
            for (int i = 0; i < enabledPackages.size() && i < 5; i++) {
                String pkg = enabledPackages.get(i);
                String label = pkg;
                String version = null;
                try {
                    label = String.valueOf(pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)));
                    PackageInfo info = pm.getPackageInfo(pkg, 0);
                    if (info.versionName != null && !info.versionName.trim().isEmpty()) {
                        version = info.versionName.trim();
                    }
                } catch (Throwable ignored) {
                }
                String entry = label + " (" + pkg + ")";
                if (version != null) {
                    entry += " v" + version;
                }
                shortNames.add(entry);
            }
            if (enabledPackages.size() > 5) {
                shortNames.add("+" + (enabledPackages.size() - 5) + "…");
            }
            addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_enabled_apps_title),
                    Status.PASS,
                    getString(R.string.doctor_check_enabled_apps_ok,
                            enabledPackages.size(), joinStrings(shortNames, ", ")));
        }
    }

    private void buildTargetLocalPrefsCheck(Context context, PackageManager pm,
                                            String targetPkg, boolean enabledInApp) {
        if (!enabledInApp) {
            return;
        }
        SharedPreferences local = sharedPrefUtils.getSharedPreferences(context, targetPkg);
        if (!local.contains("LocalEnabled")) {
            addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_prefs_title),
                    Status.PASS, getString(R.string.doctor_check_target_prefs_ok_no_file));
            return;
        }
        boolean localEnabled = local.getBoolean("LocalEnabled", false);
        boolean overRide = local.getBoolean("OverRide", false);
        String termux = getString(R.string.doctor_cmd_target_prefs_permissions, targetPkg);
        if (!localEnabled) {
            Check prefsCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_prefs_title),
                    Status.WARN,
                    getString(R.string.doctor_check_target_prefs_mismatch, localEnabled));
            prefsCheck.withFix(getString(R.string.doctor_fix_target_prefs_mismatch), termux);
            return;
        }
        File dir = new File(context.getApplicationInfo().dataDir, "shared_prefs");
        File localFile = new File(dir, targetPkg + ".xml");
        String mode = "?";
        boolean readable = false;
        if (localFile.exists()) {
            try {
                StructStat stat = Os.stat(localFile.getAbsolutePath());
                mode = String.format(Locale.US, "%04o", stat.st_mode & 0777);
                readable = (stat.st_mode & OsConstants.S_IROTH) != 0;
            } catch (Throwable ignored) {
            }
        }
        if (!readable) {
            Check prefsCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_prefs_title),
                    Status.WARN,
                    getString(R.string.doctor_check_target_prefs_perm, mode));
            prefsCheck.withFix(getString(R.string.doctor_fix_target_prefs_mismatch), termux);
        } else {
            addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_prefs_title),
                    Status.PASS,
                    getString(R.string.doctor_check_target_prefs_ok, overRide));
        }
    }

    private void buildTargetScopeCheck(Context context, String targetPkg) {
        boolean bridgeActive = utils.isExpModuleActive(context);
        if (!bridgeActive) {
            Check scopeCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_scope_title),
                    Status.WARN, getString(R.string.doctor_check_target_scope_unknown));
            scopeCheck.withFix(getString(R.string.doctor_fix_target_scope),
                    getString(R.string.doctor_cmd_target_scope, targetPkg));
            return;
        }
        List<String> scoped = utils.getExpApps(context);
        if (scoped.contains(targetPkg)) {
            addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_scope_title),
                    Status.PASS, getString(R.string.doctor_check_target_scope_ok, targetPkg));
        } else {
            String termux = getString(R.string.doctor_cmd_target_scope, targetPkg)
                    /* Use the platform binary explicitly: Termux ships its own
                       `am` wrapper in PATH, and after `su -c` that wrapper
                       rejects `force-stop` (unknown command). */
                    + "\nsu -c '/system/bin/am force-stop " + targetPkg + "'";
            Check scopeCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                    getString(R.string.doctor_check_target_scope_title),
                    Status.FAIL,
                    getString(R.string.doctor_check_target_scope_missing, targetPkg));
            scopeCheck.withFix(getString(R.string.doctor_fix_target_scope), termux);
        }
    }

    private void buildTargetComposeCheck(PackageManager pm, String targetPkg) {
        final Check uiCheck = addCheck(GROUP_TARGET, R.string.doctor_group_target,
                getString(R.string.doctor_check_target_ui_title),
                Status.RUNNING, getString(R.string.doctor_check_target_ui_running));
        final int generation = auditGeneration;
        new Thread(() -> {
            Boolean compose = detectJetpackCompose(pm, targetPkg);
            mainHandler.post(() -> {
                if (generation != auditGeneration || !isAdded()) {
                    return;
                }
                if (compose == null) {
                    uiCheck.status = Status.WARN;
                    uiCheck.detail = getString(R.string.doctor_check_target_ui_unknown);
                } else if (compose) {
                    uiCheck.status = Status.WARN;
                    uiCheck.detail = getString(R.string.doctor_check_target_ui_compose);
                    uiCheck.fix = getString(R.string.doctor_fix_target_ui_compose);
                } else {
                    uiCheck.status = Status.PASS;
                    uiCheck.detail = getString(R.string.doctor_check_target_ui_views);
                }
                render();
            });
        }, "AllTrans-ComposeCheck").start();
    }

    /** Returns TRUE/FALSE when the APK was readable, NULL when inspection failed. */
    private static Boolean detectJetpackCompose(PackageManager pm, String packageName) {
        try {
            ApplicationInfo info = pm.getApplicationInfo(packageName, 0);
            List<String> apks = new ArrayList<>();
            if (info.sourceDir != null) {
                apks.add(info.sourceDir);
            }
            if (info.splitSourceDirs != null) {
                Collections.addAll(apks, info.splitSourceDirs);
            }
            for (String apkPath : apks) {
                if (apkPath == null || apkPath.isEmpty()) {
                    continue;
                }
                ZipFile zip = null;
                try {
                    zip = new ZipFile(apkPath);
                    Enumeration<? extends ZipEntry> entries = zip.entries();
                    while (entries.hasMoreElements()) {
                        ZipEntry entry = entries.nextElement();
                        String name = entry.getName();
                        if (name == null || !name.startsWith("classes")
                                || !name.endsWith(".dex")) {
                            continue;
                        }
                        InputStream in = null;
                        try {
                            in = zip.getInputStream(entry);
                            if (streamContains(in, COMPOSE_UI_MARKER)) {
                                return Boolean.TRUE;
                            }
                        } finally {
                            if (in != null) {
                                try {
                                    in.close();
                                } catch (Throwable ignored) {
                                }
                            }
                        }
                    }
                } finally {
                    if (zip != null) {
                        try {
                            zip.close();
                        } catch (Throwable ignored) {
                        }
                    }
                }
            }
            return Boolean.FALSE;
        } catch (Throwable e) {
            utils.debugLog("Doctor: Compose detection failed for " + packageName + ": "
                    + e);
            return null;
        }
    }

    private static boolean streamContains(InputStream in, byte[] needle) throws IOException {
        byte[] buffer = new byte[64 * 1024];
        int matched = 0;
        int read;
        while ((read = in.read(buffer)) != -1) {
            for (int i = 0; i < read; i++) {
                byte b = buffer[i];
                while (matched > 0 && b != needle[matched]) {
                    matched = 0;
                }
                if (b == needle[matched]) {
                    matched++;
                    if (matched == needle.length) {
                        return true;
                    }
                }
            }
        }
        return false;
    }

    // ---------------------------------------------------------------------
    // Backup group
    // ---------------------------------------------------------------------

    private void buildBackupChecks(Context context) {
        long lastBackupAt = BackupManager.getLastBackupAt(context);
        String lastBackupVersion = BackupManager.getLastBackupVersion(context);
        int lastBackupApps = BackupManager.getLastBackupAppCount(context);
        String formattedDate = BackupManager.formatDate(lastBackupAt);
        if (lastBackupAt <= 0L) {
            Check backupCheck = addCheck(GROUP_BACKUP, R.string.doctor_group_backup,
                    getString(R.string.doctor_check_backup_title),
                    Status.WARN, getString(R.string.doctor_check_backup_missing));
            backupCheck.withFix(getString(R.string.doctor_fix_backup), "");
        } else if (!BuildConfig.VERSION_NAME.equals(lastBackupVersion)) {
            Check backupCheck = addCheck(GROUP_BACKUP, R.string.doctor_group_backup,
                    getString(R.string.doctor_check_backup_title),
                    Status.WARN,
                    getString(R.string.doctor_check_backup_old,
                            lastBackupVersion, formattedDate, BuildConfig.VERSION_NAME));
            backupCheck.withFix(getString(R.string.doctor_fix_backup), "");
        } else {
            addCheck(GROUP_BACKUP, R.string.doctor_group_backup,
                    getString(R.string.doctor_check_backup_title),
                    Status.PASS,
                    getString(R.string.doctor_check_backup_ok,
                            formattedDate, lastBackupVersion, lastBackupApps));
        }
    }

    // ---------------------------------------------------------------------
    // Rendering and dialogs
    // ---------------------------------------------------------------------

    private static String statusSymbol(Status status) {
        switch (status) {
            case PASS:
                return SYMBOL_PASS;
            case FAIL:
                return SYMBOL_FAIL;
            case WARN:
                return SYMBOL_WARN;
            default:
                return SYMBOL_RUNNING;
        }
    }

    private void render() {
        PreferenceScreen screen = getPreferenceScreen();
        Context context = getContext();
        if (screen == null || context == null) {
            return;
        }
        for (int i = screen.getPreferenceCount() - 1; i >= 0; i--) {
            Preference preference = screen.getPreference(i);
            if (preference.getKey() != null && preference.getKey().startsWith("doctor_group_")) {
                screen.removePreference(preference);
            }
        }

        Map<String, PreferenceCategory> categories = new LinkedHashMap<>();
        int categoryIndex = 0;
        for (final Check check : checks) {
            PreferenceCategory category = categories.get(check.groupKey);
            if (category == null) {
                category = new PreferenceCategory(context);
                category.setKey("doctor_group_" + categoryIndex);
                category.setTitle(check.groupTitleRes);
                category.setOrder(100 + categoryIndex);
                screen.addPreference(category);
                categories.put(check.groupKey, category);
                categoryIndex++;
            }
            Preference preference = new Preference(context);
            preference.setPersistent(false);
            preference.setTitle(statusSymbol(check.status) + " " + check.title);
            String summary = check.detail == null ? "" : check.detail;
            if (!check.fix.isEmpty() || !check.termux.isEmpty()) {
                summary = summary + "\n" + getString(R.string.doctor_tap_for_fix);
            }
            preference.setSummary(summary);
            preference.setOnPreferenceClickListener(pref -> {
                showCheckDialog(check);
                return true;
            });
            category.addPreference(preference);
        }
        updateHeader();
    }

    private void updateHeader() {
        int pass = 0;
        int warn = 0;
        int fail = 0;
        int running = 0;
        for (Check check : checks) {
            switch (check.status) {
                case PASS:
                    pass++;
                    break;
                case WARN:
                    warn++;
                    break;
                case FAIL:
                    fail++;
                    break;
                default:
                    running++;
                    break;
            }
        }
        String overall;
        if (running > 0) {
            overall = getString(R.string.doctor_summary_running);
        } else if (fail > 0) {
            overall = getString(R.string.doctor_summary_fail, fail, warn);
        } else if (warn > 0) {
            overall = getString(R.string.doctor_summary_warn, warn);
        } else {
            overall = getString(R.string.doctor_summary_ok);
        }
        if (summaryPreference != null) {
            summaryPreference.setTitle(overall);
            String time = new SimpleDateFormat("HH:mm:ss", Locale.getDefault())
                    .format(new Date(lastRunAt));
            summaryPreference.setSummary(getString(R.string.doctor_summary_detail,
                    time, pass, warn, fail));
        }
        if (targetPreference != null) {
            if (currentTargetPackage.isEmpty()) {
                targetPreference.setSummary(R.string.doctor_target_app_summary_none);
            } else if (targetInstalled) {
                String summary = currentTargetLabel + " (" + currentTargetPackage + ")";
                if (currentTargetVersion != null && !currentTargetVersion.isEmpty()
                        && !"?".equals(currentTargetVersion)) {
                    summary += " v" + currentTargetVersion;
                }
                targetPreference.setSummary(summary);
            } else {
                targetPreference.setSummary(getString(
                        R.string.doctor_target_app_summary_missing, currentTargetPackage));
            }
        }
        if (openTargetPreference != null) {
            openTargetPreference.setVisible(targetInstalled);
        }
    }

    private void showCheckDialog(Check check) {
        Context context = getContext();
        if (context == null) {
            return;
        }
        StringBuilder message = new StringBuilder();
        if (check.detail != null) {
            message.append(check.detail);
        }
        if (!check.fix.isEmpty()) {
            message.append("\n\n").append(getString(R.string.doctor_fix_label))
                    .append("\n").append(check.fix);
        }
        if (!check.termux.isEmpty()) {
            message.append("\n\n").append(getString(R.string.doctor_termux_label))
                    .append("\n").append(check.termux);
        }
        MaterialAlertDialogBuilder builder = new MaterialAlertDialogBuilder(context)
                .setTitle(statusSymbol(check.status) + " " + check.title)
                .setMessage(message.toString())
                .setPositiveButton(android.R.string.ok, null);
        if (!check.termux.isEmpty()) {
            builder.setNeutralButton(R.string.doctor_copy_termux, (dialog, which) ->
                    copyToClipboard(getString(R.string.doctor_termux_clip_label), check.termux));
        }
        builder.show();
    }

    private void copyToClipboard(String label, String text) {
        Context context = getContext();
        if (context == null) {
            return;
        }
        ClipboardManager clipboard =
                (ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
        if (clipboard != null) {
            clipboard.setPrimaryClip(ClipData.newPlainText(label, text));
            Toast.makeText(context, R.string.doctor_copied, Toast.LENGTH_SHORT).show();
        }
    }

    private String buildReport() {
        StringBuilder report = new StringBuilder();
        report.append(getString(R.string.doctor_report_header)).append('\n');
        report.append(getString(R.string.doctor_report_generated,
                BackupManager.formatDate(System.currentTimeMillis()),
                BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)).append('\n');
        int pass = 0;
        int warn = 0;
        int fail = 0;
        int running = 0;
        for (Check check : checks) {
            if (check.status == Status.PASS) {
                pass++;
            } else if (check.status == Status.WARN) {
                warn++;
            } else if (check.status == Status.FAIL) {
                fail++;
            } else {
                running++;
            }
        }
        Status overallStatus = running > 0 ? Status.RUNNING
                : fail > 0 ? Status.FAIL : warn > 0 ? Status.WARN : Status.PASS;
        report.append(getString(R.string.doctor_report_overall,
                statusSymbol(overallStatus))).append('\n');
        report.append(getString(R.string.doctor_summary_detail,
                new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault())
                        .format(new Date(lastRunAt)),
                pass, warn, fail)).append("\n\n");

        String lastGroup = "";
        for (Check check : checks) {
            if (!check.groupKey.equals(lastGroup)) {
                report.append('[').append(getString(check.groupTitleRes)).append("]\n");
                lastGroup = check.groupKey;
            }
            report.append(statusSymbol(check.status)).append(' ')
                    .append(check.title).append(" — ")
                    .append(check.detail == null ? "" : check.detail).append('\n');
            if (!check.fix.isEmpty()) {
                report.append("  ").append(getString(R.string.doctor_fix_label))
                        .append(' ').append(check.fix).append('\n');
            }
            if (!check.termux.isEmpty()) {
                report.append("  ").append(getString(R.string.doctor_termux_label)).append('\n');
                for (String line : check.termux.split("\n")) {
                    report.append("    ").append(line).append('\n');
                }
            }
        }
        return report.toString();
    }

    // ---------------------------------------------------------------------
    // App picker & target app test
    // ---------------------------------------------------------------------

    private void showAppPicker() {
        Context context = getContext();
        if (context == null) {
            return;
        }
        final List<AppEntry> entries = loadLaunchableApps(context);
        if (entries.isEmpty()) {
            return;
        }
        View view = LayoutInflater.from(context).inflate(R.layout.dialog_app_picker, null);
        EditText search = view.findViewById(R.id.app_picker_search);
        ListView list = view.findViewById(R.id.app_picker_list);
        final AppPickerAdapter adapter = new AppPickerAdapter(context, entries);
        list.setAdapter(adapter);

        final AlertDialog dialog = new MaterialAlertDialogBuilder(context)
                .setTitle(R.string.doctor_app_picker_title)
                .setView(view)
                .setNegativeButton(android.R.string.cancel, null)
                .create();
        search.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            @Override
            public void afterTextChanged(Editable s) {
                adapter.filter(s == null ? "" : s.toString());
            }
        });
        list.setOnItemClickListener((parent, itemView, position, id) -> {
            AppEntry entry = adapter.getItem(position);
            BackupManager.setTargetPackage(context, entry.packageName);
            dialog.dismiss();
            runAudit();
        });
        dialog.show();
    }

    private List<AppEntry> loadLaunchableApps(Context context) {
        PackageManager pm = context.getPackageManager();
        SharedPreferences prefs = sharedPrefUtils.getSharedPreferences(
                context, BackupManager.GLOBAL_PREFS);
        List<AppEntry> entries = new ArrayList<>();
        for (ApplicationInfo info : pm.getInstalledApplications(0)) {
            if (info.packageName.equals(context.getPackageName())) {
                continue;
            }
            if (pm.getLaunchIntentForPackage(info.packageName) == null) {
                continue;
            }
            AppEntry entry = new AppEntry();
            entry.label = String.valueOf(pm.getApplicationLabel(info));
            entry.packageName = info.packageName;
            entry.enabled = prefs.getBoolean(info.packageName, false);
            entries.add(entry);
        }
        Collections.sort(entries, (a, b) -> {
            if (a.enabled != b.enabled) {
                return a.enabled ? -1 : 1;
            }
            int labelCompare = a.label.compareToIgnoreCase(b.label);
            if (labelCompare != 0) {
                return labelCompare;
            }
            return a.packageName.compareTo(b.packageName);
        });
        return entries;
    }

    private class AppPickerAdapter extends BaseAdapter {
        private final Context context;
        private final List<AppEntry> allEntries;
        private final List<AppEntry> visibleEntries = new ArrayList<>();
        private final String enabledBadge;

        AppPickerAdapter(Context context, List<AppEntry> entries) {
            this.context = context;
            this.allEntries = entries;
            this.visibleEntries.addAll(entries);
            this.enabledBadge = context.getString(R.string.doctor_app_enabled_badge);
        }

        void filter(String query) {
            String normalized = query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
            visibleEntries.clear();
            if (normalized.isEmpty()) {
                visibleEntries.addAll(allEntries);
            } else {
                for (AppEntry entry : allEntries) {
                    if (entry.label.toLowerCase(Locale.ROOT).contains(normalized)
                            || entry.packageName.toLowerCase(Locale.ROOT).contains(normalized)) {
                        visibleEntries.add(entry);
                    }
                }
            }
            notifyDataSetChanged();
        }

        @Override
        public int getCount() {
            return visibleEntries.size();
        }

        @Override
        public AppEntry getItem(int position) {
            return visibleEntries.get(position);
        }

        @Override
        public long getItemId(int position) {
            return position;
        }

        @NonNull
        @Override
        public View getView(int position, View convertView, @NonNull ViewGroup parent) {
            if (convertView == null) {
                convertView = LayoutInflater.from(context)
                        .inflate(android.R.layout.simple_list_item_2, parent, false);
            }
            AppEntry entry = getItem(position);
            TextView firstLine = convertView.findViewById(android.R.id.text1);
            TextView secondLine = convertView.findViewById(android.R.id.text2);
            firstLine.setText((entry.enabled ? enabledBadge : "") + entry.label);
            secondLine.setText(entry.packageName);
            return convertView;
        }
    }

    private void showTargetTestDialog() {
        Context context = getContext();
        if (context == null || !targetInstalled || currentTargetPackage.isEmpty()) {
            return;
        }
        final Intent launchIntent =
                context.getPackageManager().getLaunchIntentForPackage(currentTargetPackage);
        if (launchIntent == null) {
            Toast.makeText(context, R.string.doctor_open_target_no_launcher,
                    Toast.LENGTH_LONG).show();
            return;
        }
        final String commands = buildTargetTestCommands(currentTargetPackage);
        new MaterialAlertDialogBuilder(context)
                .setTitle(getString(R.string.doctor_open_target_dialog_title,
                        currentTargetLabel))
                .setMessage(R.string.doctor_open_target_dialog_message)
                .setPositiveButton(R.string.doctor_open_target_btn, (dialog, which) -> {
                    try {
                        startActivity(launchIntent);
                    } catch (Throwable e) {
                        Toast.makeText(context, String.valueOf(e.getMessage()),
                                Toast.LENGTH_LONG).show();
                    }
                })
                .setNeutralButton(R.string.doctor_open_target_copy, (dialog, which) ->
                        copyToClipboard(getString(R.string.doctor_termux_clip_label), commands))
                .setNegativeButton(android.R.string.cancel, null)
                .show();
    }

    private static String buildTargetTestCommands(String packageName) {
        String safePackage = packageName != null && packageName.matches("[A-Za-z0-9_.]+")
                ? packageName : "<package>";
        /* Use the platform binary explicitly: Termux's `am` wrapper rejects
           `force-stop` when inherited through `su -c`. */
        return "su -c '/system/bin/am force-stop " + safePackage + "'\n"
                + "su -c 'logcat -d -s AllTrans | tail -80'\n"
                + "su -c '" + VECTOR_CLI + " log cat | tail -80'";
    }

    private static String joinStrings(List<String> values, String separator) {
        StringBuilder builder = new StringBuilder();
        for (int i = 0; i < values.size(); i++) {
            if (i > 0) {
                builder.append(separator);
            }
            builder.append(values.get(i));
        }
        return builder.toString();
    }
}
