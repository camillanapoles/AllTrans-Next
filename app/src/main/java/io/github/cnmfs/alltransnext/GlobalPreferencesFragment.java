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

package io.github.cnmfs.alltransnext;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.ProgressDialog;
import android.content.ContentResolver;
import android.content.Context;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.net.Uri;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.Collator;
import java.util.concurrent.TimeUnit;
import android.os.Bundle;
import android.util.Log;
import android.widget.Toast;

import com.google.android.gms.tasks.OnFailureListener;
import com.google.android.gms.tasks.OnSuccessListener;
import com.google.mlkit.nl.translate.TranslateLanguage;
import com.google.mlkit.nl.translate.Translation;
import com.google.mlkit.nl.translate.Translator;
import com.google.mlkit.nl.translate.TranslatorOptions;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.Arrays;
import java.util.Iterator;
import java.util.Map;
import java.util.TreeMap;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.annotation.NonNull;
import androidx.appcompat.app.AlertDialog;

import com.google.android.material.dialog.MaterialAlertDialogBuilder;
import androidx.preference.EditTextPreference;
import androidx.preference.ListPreference;
import androidx.preference.Preference;
import androidx.preference.PreferenceFragmentCompat;
import androidx.preference.PreferenceManager;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okhttp3.ResponseBody;


public class GlobalPreferencesFragment extends PreferenceFragmentCompat {

    private static final String AZURE_TEST_URL =
            "https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&to=en";
    private static final String AZURE_TEST_TEXT = "Olá";
    private static final MediaType JSON_MEDIA_TYPE =
            MediaType.parse("application/json; charset=UTF-8");
    private static final int MAX_BACKUP_BYTES = 2 * 1024 * 1024;

    private ActivityResultLauncher<String> exportBackupLauncher;
    private ActivityResultLauncher<String[]> restoreBackupLauncher;

    private CharSequence[] withAutoDetectLanguage(CharSequence[] baseEntries) {
        CharSequence[] entriesWithAuto = new CharSequence[baseEntries.length + 1];
        entriesWithAuto[0] = getString(R.string.Auto_detect_micro);
        System.arraycopy(baseEntries, 0, entriesWithAuto, 1, baseEntries.length);
        return entriesWithAuto;
    }

    private CharSequence[] withAutoDetectLanguageCodes(CharSequence[] baseValues) {
        CharSequence[] valuesWithAuto = new CharSequence[baseValues.length + 1];
        valuesWithAuto[0] = "auto";
        System.arraycopy(baseValues, 0, valuesWithAuto, 1, baseValues.length);
        return valuesWithAuto;
    }

    @SuppressLint("ApplySharedPref")
    private void handleSubProviderChange() {
        ListPreference translatorProvider = findPreference("TranslatorProvider");
        SharedPreferences sharedPreferences = getPreferenceManager().getSharedPreferences();
        assert translatorProvider != null;
        boolean isNew = true;
        if (sharedPreferences.contains("EnableYandex")){
            String subscriptionKey1 = sharedPreferences.getString("SubscriptionKey", "Enter");
            if (subscriptionKey1 != null && !subscriptionKey1.startsWith("Enter") && !subscriptionKey1.equals(getString(R.string.subKey_defaultValue))) {
                isNew = false;
            }
        }

        if (!isNew){
            if (sharedPreferences.getBoolean("EnableYandex", false)){
                translatorProvider.setValueIndex(2);
            } else {
                translatorProvider.setValueIndex(1);
            }
            SharedPreferences.Editor editor = sharedPreferences.edit();
            editor.remove("EnableYandex");
            editor.commit();
        }
    }

    private void setAzurePreferencesVisible(boolean visible) {
        for (String key : new String[]{"AzureRegion", "TestAzureConnection"}) {
            Preference preference = findPreference(key);
            if (preference != null) {
                preference.setVisible(visible);
                preference.setEnabled(visible);
            }
        }
    }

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

    private void updateAzureSummaries() {
        SharedPreferences prefs = getPreferenceManager().getSharedPreferences();
        Preference subscriptionKey = findPreference("SubscriptionKey");
        if (subscriptionKey != null) {
            subscriptionKey.setSummary(isMissingKey(prefs.getString("SubscriptionKey", ""))
                    ? getString(R.string.subKey_summary_unset)
                    : getString(R.string.subKey_summary_set));
        }
        Preference azureRegion = findPreference("AzureRegion");
        if (azureRegion != null) {
            String region = prefs.getString("AzureRegion", "westus3");
            if (region == null || region.trim().isEmpty()) {
                azureRegion.setSummary(R.string.azureRegion_summary_global);
            } else {
                azureRegion.setSummary(getString(R.string.azureRegion_summary_value, region.trim()));
            }
        }
    }

    private void showAzureDialog(final Activity activity, final AlertDialog progress,
                                 final Runnable showDialog) {
        if (activity == null) {
            return;
        }
        activity.runOnUiThread(() -> {
            if (progress != null && progress.isShowing()) {
                progress.dismiss();
            }
            if (activity.isFinishing() || activity.isDestroyed()) {
                return;
            }
            showDialog.run();
        });
    }

    private void testAzureConnection() {
        final Activity activity = getActivity();
        if (activity == null) {
            return;
        }
        SharedPreferences prefs = getPreferenceManager().getSharedPreferences();
        String key = prefs.getString("SubscriptionKey", "");
        if (isMissingKey(key)) {
            new MaterialAlertDialogBuilder(activity)
                    .setTitle(R.string.azure_test_missing_key_title)
                    .setMessage(R.string.azure_test_missing_key_message)
                    .setPositiveButton(android.R.string.ok, null)
                    .show();
            return;
        }
        final String subscriptionKey = key.trim();
        String regionValue = prefs.getString("AzureRegion", "westus3");
        final String region = regionValue == null ? "" : regionValue.trim();

        final AlertDialog progress = MaterialPreferenceDialogs.showProgress(
                activity, getString(R.string.azure_test_progress));
        RequestBody body;
        try {
            String requestBodyJson = new JSONArray()
                    .put(new JSONObject().put("Text", AZURE_TEST_TEXT)).toString();
            body = RequestBody.create(requestBodyJson, JSON_MEDIA_TYPE);
        } catch (Throwable e) {
            showAzureDialog(activity, progress, () -> new MaterialAlertDialogBuilder(activity)
                    .setTitle(R.string.azure_test_network_title)
                    .setMessage(activity.getString(R.string.azure_test_network_message,
                            String.valueOf(e.getMessage())))
                    .setPositiveButton(android.R.string.ok, null)
                    .show());
            return;
        }

        Request.Builder requestBuilder = new Request.Builder()
                .url(AZURE_TEST_URL)
                .post(body)
                .addHeader("Ocp-Apim-Subscription-Key", subscriptionKey)
                .addHeader("Content-Type", "application/json; charset=UTF-8");
        if (!region.isEmpty()) {
            requestBuilder.addHeader("Ocp-Apim-Subscription-Region", region);
        }
        OkHttpClient client = new OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(20, TimeUnit.SECONDS)
                .build();

        client.newCall(requestBuilder.build()).enqueue(new Callback() {
            @Override
            public void onFailure(@NonNull Call call, @NonNull IOException e) {
                String reason = e.getMessage() == null
                        ? e.getClass().getSimpleName() : e.getMessage();
                Log.w("AllTrans", "Azure Translator test network error: " + reason);
                showAzureDialog(activity, progress, () -> new MaterialAlertDialogBuilder(activity)
                        .setTitle(R.string.azure_test_network_title)
                        .setMessage(activity.getString(R.string.azure_test_network_message, reason))
                        .setPositiveButton(android.R.string.ok, null)
                        .show());
            }

            @Override
            public void onResponse(@NonNull Call call, @NonNull Response response) {
                int code = response.code();
                String responseBody = "";
                try {
                    ResponseBody responseBodyObj = response.body();
                    if (responseBodyObj != null) {
                        responseBody = responseBodyObj.string();
                    }
                } catch (Throwable e) {
                    Log.w("AllTrans", "Azure Translator test could not read response: " + e);
                } finally {
                    response.close();
                }

                if (code == 200) {
                    String translated = AZURE_TEST_TEXT;
                    try {
                        translated = new JSONArray(responseBody).getJSONObject(0)
                                .getJSONArray("translations").getJSONObject(0)
                                .getString("text");
                    } catch (Throwable e) {
                        Log.w("AllTrans", "Azure Translator test could not parse response: " + e);
                    }
                    final String translatedText = translated;
                    Log.i("AllTrans", "Azure Translator test succeeded HTTP 200");
                    showAzureDialog(activity, progress, () -> new MaterialAlertDialogBuilder(activity)
                            .setTitle(R.string.azure_test_ok_title)
                            .setMessage(activity.getString(R.string.azure_test_ok_message,
                                    AZURE_TEST_TEXT, translatedText))
                            .setPositiveButton(android.R.string.ok, null)
                            .show());
                    return;
                }

                final int hintRes;
                if (code == 401) {
                    hintRes = R.string.azure_test_hint_401;
                } else if (code == 403) {
                    hintRes = R.string.azure_test_hint_403;
                } else if (code == 404) {
                    hintRes = R.string.azure_test_hint_404;
                } else {
                    hintRes = R.string.azure_test_hint_generic;
                }
                String safeBody = responseBody.trim();
                if (safeBody.length() > 500) {
                    safeBody = safeBody.substring(0, 500) + "…";
                }
                final String bodyForDialog = safeBody;
                Log.w("AllTrans", "Azure Translator test failed HTTP " + code);
                showAzureDialog(activity, progress, () -> {
                    String shownBody = bodyForDialog.isEmpty()
                            ? activity.getString(R.string.azure_test_empty_body) : bodyForDialog;
                    new MaterialAlertDialogBuilder(activity)
                            .setTitle(activity.getString(R.string.azure_test_failed_title, code))
                            .setMessage(activity.getString(R.string.azure_test_failed_message,
                                    activity.getString(hintRes), shownBody))
                            .setPositiveButton(android.R.string.ok, null)
                            .show();
                });
            }
        });
    }

    private static String errorMessage(Throwable e) {
        if (e == null) {
            return "unknown error";
        }
        String message = e.getMessage();
        return message == null || message.trim().isEmpty()
                ? e.getClass().getSimpleName() : message;
    }

    private void registerBackupLaunchers() {
        if (exportBackupLauncher == null) {
            exportBackupLauncher = registerForActivityResult(
                    new ActivityResultContracts.CreateDocument("application/json"),
                    this::onExportBackupDestination);
        }
        if (restoreBackupLauncher == null) {
            restoreBackupLauncher = registerForActivityResult(
                    new ActivityResultContracts.OpenDocument(),
                    this::onRestoreBackupSource);
        }
    }

    private void openDoctor() {
        Activity activity = getActivity();
        if (activity instanceof MainActivity) {
            ((MainActivity) activity).openDoctor(null);
        }
    }

    private void updateBackupSummaries() {
        Preference restoreBackup = findPreference("RestoreBackup");
        Context context = getContext();
        if (restoreBackup == null || context == null) {
            return;
        }
        long lastBackupAt = BackupManager.getLastBackupAt(context);
        if (lastBackupAt > 0L) {
            restoreBackup.setSummary(getString(R.string.backup_restore_summary_last,
                    BackupManager.formatDate(lastBackupAt),
                    BackupManager.getLastBackupVersion(context),
                    BackupManager.getLastBackupAppCount(context)));
        } else {
            restoreBackup.setSummary(R.string.backup_restore_summary);
        }
    }

    private void startExportBackup() {
        final Activity activity = getActivity();
        final Context context = getContext();
        if (activity == null || context == null) {
            return;
        }
        final BackupManager.BackupInfo info = BackupManager.previewInfo(context);
        new MaterialAlertDialogBuilder(activity)
                .setTitle(R.string.backup_export_confirm_title)
                .setMessage(getString(R.string.backup_export_confirm_message,
                        info.globalCount, info.appCount))
                .setPositiveButton(R.string.backup_export_action, (dialog, which) -> {
                    if (exportBackupLauncher != null) {
                        exportBackupLauncher.launch(BackupManager.suggestedFileName());
                    }
                })
                .setNegativeButton(android.R.string.cancel, null)
                .show();
    }

    private void onExportBackupDestination(Uri uri) {
        Context context = getContext();
        if (uri == null || context == null) {
            return;
        }
        try {
            String json = BackupManager.buildBackupJson(context);
            BackupManager.BackupInfo info = BackupManager.previewInfo(context);
            ContentResolver resolver = context.getContentResolver();
            try (OutputStream out = resolver.openOutputStream(uri, "wt")) {
                if (out == null) {
                    throw new IOException("Cannot open output stream");
                }
                out.write(json.getBytes(StandardCharsets.UTF_8));
                out.flush();
            }
            BackupManager.recordBackup(context, info);
            updateBackupSummaries();
            Toast.makeText(context, getString(R.string.backup_export_success,
                    info.globalCount, info.appCount), Toast.LENGTH_LONG).show();
        } catch (Throwable e) {
            Toast.makeText(context, getString(R.string.backup_export_failed,
                    errorMessage(e)), Toast.LENGTH_LONG).show();
        }
    }

    private void startRestoreBackup() {
        if (restoreBackupLauncher != null) {
            restoreBackupLauncher.launch(new String[]{"*/*"});
        }
    }

    private static String readBackupFile(Context context, Uri uri) throws IOException {
        ContentResolver resolver = context.getContentResolver();
        try (InputStream in = resolver.openInputStream(uri)) {
            if (in == null) {
                throw new IOException("Cannot open input stream");
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int total = 0;
            int read;
            while ((read = in.read(buffer)) != -1) {
                total += read;
                if (total > MAX_BACKUP_BYTES) {
                    throw new IOException("Backup file is too large (limit 2 MB)");
                }
                out.write(buffer, 0, read);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private void onRestoreBackupSource(Uri uri) {
        final Context context = getContext();
        if (uri == null || context == null) {
            return;
        }
        final String json;
        try {
            json = readBackupFile(context, uri);
        } catch (Throwable e) {
            Toast.makeText(context, getString(R.string.backup_reading_failed,
                    errorMessage(e)), Toast.LENGTH_LONG).show();
            return;
        }
        final BackupManager.BackupInfo info;
        try {
            info = BackupManager.inspectBackupJson(json);
        } catch (Throwable e) {
            new MaterialAlertDialogBuilder(context)
                    .setTitle(R.string.backup_invalid_title)
                    .setMessage(getString(R.string.backup_invalid_message, errorMessage(e)))
                    .setPositiveButton(android.R.string.ok, null)
                    .show();
            return;
        }
        String keyNotice = info.hasSubscriptionKey
                ? getString(R.string.backup_restore_contains_key) : "";
        new MaterialAlertDialogBuilder(context)
                .setTitle(R.string.backup_restore_confirm_title)
                .setMessage(getString(R.string.backup_restore_confirm_message,
                        info.createdAtText, info.appVersion, info.globalCount, info.appCount,
                        keyNotice, BuildConfig.VERSION_NAME))
                .setPositiveButton(R.string.backup_restore_action,
                        (dialog, which) -> restoreBackup(json))
                .setNegativeButton(android.R.string.cancel, null)
                .show();
    }

    private void restoreBackup(String json) {
        final Context context = getContext();
        final Activity activity = getActivity();
        if (context == null) {
            return;
        }
        try {
            BackupManager.RestoreResult result =
                    BackupManager.restoreBackupJson(context, json);
            updateAzureSummaries();
            updateBackupSummaries();
            new MaterialAlertDialogBuilder(context)
                    .setTitle(R.string.backup_restore_success_title)
                    .setMessage(getString(R.string.backup_restore_success_message,
                            result.globalCount, result.appCount, result.backupVersion))
                    .setPositiveButton(android.R.string.ok, (dialog, which) -> {
                        if (activity != null && !activity.isFinishing()) {
                            activity.recreate();
                        }
                    })
                    .setCancelable(false)
                    .show();
        } catch (Throwable e) {
            new MaterialAlertDialogBuilder(context)
                    .setTitle(R.string.backup_restore_failed_title)
                    .setMessage(getString(R.string.backup_restore_failed_message,
                            errorMessage(e)))
                    .setPositiveButton(android.R.string.ok, null)
                    .show();
        }
    }

    private void handleProviderChange(String translatorProviderSelected){
        if (translatorProviderSelected.equals("y")) {
            ListPreference translateFromLanguage = findPreference("TranslateFromLanguage");
            ListPreference translateToLanguage = findPreference("TranslateToLanguage");
            Preference subscriptionKey = findPreference("SubscriptionKey");
            assert translateFromLanguage != null;
            assert translateToLanguage != null;
            assert subscriptionKey != null;
            translateFromLanguage.setEntries(R.array.languageNamesYandex);
            translateFromLanguage.setEntryValues(R.array.languageCodesYandex);
            translateToLanguage.setEntries(R.array.languageNamesYandex);
            translateToLanguage.setEntryValues(R.array.languageCodesYandex);
            translateFromLanguage.setVisible(true);
            translateFromLanguage.setEnabled(true);
            subscriptionKey.setTitle(getString(R.string.subKey_yandex));
            subscriptionKey.setEnabled(true);
            setAzurePreferencesVisible(false);
        } else if (translatorProviderSelected.equals("m")){
            ListPreference translateFromLanguage = findPreference("TranslateFromLanguage");
            ListPreference translateToLanguage = findPreference("TranslateToLanguage");
            Preference subscriptionKey = findPreference("SubscriptionKey");
            assert translateFromLanguage != null;
            assert translateToLanguage != null;
            assert subscriptionKey != null;
            translateFromLanguage.setEntries(R.array.languageNames);
            translateFromLanguage.setEntryValues(R.array.languageCodes);
            translateToLanguage.setEntries(R.array.languageNames);
            translateToLanguage.setEntryValues(R.array.languageCodes);
            translateFromLanguage.setVisible(true);
            translateFromLanguage.setEnabled(true);
            subscriptionKey.setTitle(getString(R.string.subKey_micro));
            subscriptionKey.setEnabled(true);
            setAzurePreferencesVisible(true);
        } else {
            ListPreference translateFromLanguage = findPreference("TranslateFromLanguage");
            ListPreference translateToLanguage = findPreference("TranslateToLanguage");
            EditTextPreference subscriptionKey = findPreference("SubscriptionKey");
            assert translateFromLanguage != null;
            assert translateToLanguage != null;
            assert subscriptionKey != null;

            CharSequence[] googleNames = getResources().getTextArray(R.array.languageNamesGoogle);
            CharSequence[] googleCodes = getResources().getTextArray(R.array.languageCodesGoogle);
            translateFromLanguage.setEntries(withAutoDetectLanguage(googleNames));
            translateFromLanguage.setEntryValues(withAutoDetectLanguageCodes(googleCodes));
            translateToLanguage.setEntries(R.array.languageNamesGoogle);
            translateToLanguage.setEntryValues(R.array.languageCodesGoogle);
            translateFromLanguage.setValue("auto");
            translateFromLanguage.setVisible(false);
            translateFromLanguage.setEnabled(false);
            subscriptionKey.setEnabled(false);
            setAzurePreferencesVisible(false);
        }
    }

    private void sortListPreferenceByEntries(String preferenceKey) {
        ListPreference preference = findPreference(preferenceKey);
        assert preference != null;
        Iterator<CharSequence> labels = Arrays.asList(preference.getEntries()).iterator();
        Iterator<CharSequence> keys = Arrays.asList(preference.getEntryValues()).iterator();
        Collator sortRules = Collator.getInstance(getResources().getConfiguration().locale);
        sortRules.setStrength(Collator.PRIMARY);
        TreeMap<CharSequence, CharSequence> sorter = new TreeMap<>(sortRules);
        int size = 0;
        while (labels.hasNext() && keys.hasNext()) {
            sorter.put(labels.next(), keys.next());
            size++;
        }
        CharSequence[] sortedLabels = new CharSequence[size];
        CharSequence[] sortedValues = new CharSequence[size];
        Iterator<Map.Entry<CharSequence, CharSequence>> entryIterator = sorter.entrySet().iterator();
        if (entryIterator.hasNext()) {
            for (int i = 0; i < size ; i++) {
                Map.Entry<CharSequence, CharSequence> entry = entryIterator.next();
                sortedLabels[i] = entry.getKey();
                sortedValues[i] = entry.getValue();
            }
        }
        preference.setEntries(sortedLabels);
        preference.setEntryValues(sortedValues);
    }

    private void downloadModel(String translateLanguageSelected, boolean isFromLanguage){
        ListPreference translatorProvider1 = findPreference("TranslatorProvider");
        assert translatorProvider1 != null;
        String translatorProviderSelected1 = translatorProvider1.getValue();
        if (!translatorProviderSelected1.equals("g")) {
            return;
        }
        if (isFromLanguage && "auto".equals(translateLanguageSelected)) {
            return;
        }
        utils.debugLog("Downloading Translation model for Language " + translateLanguageSelected + " isFromLanguage " + isFromLanguage);
        String sourceLanguage;
        String targetLanguage;
        if (isFromLanguage) {
            sourceLanguage = translateLanguageSelected;
            targetLanguage = TranslateLanguage.ENGLISH;
        } else {
            sourceLanguage = TranslateLanguage.ENGLISH;
            targetLanguage = translateLanguageSelected;
        }
        TranslatorOptions options =
                new TranslatorOptions.Builder()
                        .setSourceLanguage(sourceLanguage)
                        .setTargetLanguage(targetLanguage)
                        .build();
        final Translator englishGermanTranslator = Translation.getClient(options);

        MaterialAlertDialogBuilder adb = new MaterialAlertDialogBuilder(getContext());
        adb.setMessage(R.string.ask_download);
        adb.setPositiveButton(R.string.download_now, new DialogInterface.OnClickListener() {
            public void onClick(final DialogInterface dialogInterface, int which) {
                final AlertDialog dialog = MaterialPreferenceDialogs.showProgress(
                        getContext(), getString(R.string.downloading));

                englishGermanTranslator.downloadModelIfNeeded()
                        .addOnSuccessListener(
                                new OnSuccessListener<Void>() {
                                    @Override
                                    public void onSuccess(Void v) {
                                        utils.debugLog("Successfully Downloaded Translation model!");
                                        dialogInterface.dismiss();
                                        dialog.dismiss();
                                        int duration = Toast.LENGTH_SHORT;
                                        Toast toast = Toast.makeText(getContext(), R.string.download_sucess, duration);
                                        toast.show();
                                    }
                                })
                        .addOnFailureListener(
                                new OnFailureListener() {
                                    @Override
                                    public void onFailure(@NonNull Exception e) {
                                        utils.debugLog("Could not Downloaded Translation model!");
                                        utils.debugLog("Downloaded error - " + Log.getStackTraceString(e));
                                        dialogInterface.dismiss();
                                        dialog.dismiss();
                                        int duration = Toast.LENGTH_SHORT;
                                        Toast toast = Toast.makeText(getContext(), R.string.download_failure, duration);
                                        toast.show();
                                    }
                                });
            }
        });
        adb.setNegativeButton(R.string.cancel, new DialogInterface.OnClickListener() {
            public void onClick(DialogInterface dialogInterface, int which) {
                dialogInterface.dismiss();
            }
        });
        adb.show();
    }

    @Override
    public void onCreatePreferences(Bundle bundle, String rootKey) {
        PreferenceManager preferenceManager = getPreferenceManager();
        sharedPrefUtils.setWorldReadableMode(preferenceManager);
        preferenceManager.setSharedPreferencesName("AllTransPref");
        addPreferencesFromResource(R.xml.preferences);
        registerBackupLaunchers();

        SharedPreferences preferences = preferenceManager.getSharedPreferences();
        if (!preferences.contains("AzureRegion")) {
            preferences.edit().putString("AzureRegion", "westus3").apply();
        }
        updateAzureSummaries();
        updateBackupSummaries();

        Preference runDoctorPreference = findPreference("RunDoctor");
        if (runDoctorPreference != null) {
            runDoctorPreference.setOnPreferenceClickListener(preference -> {
                openDoctor();
                return true;
            });
        }
        Preference exportBackupPreference = findPreference("ExportBackup");
        if (exportBackupPreference != null) {
            exportBackupPreference.setOnPreferenceClickListener(preference -> {
                startExportBackup();
                return true;
            });
        }
        Preference restoreBackupPreference = findPreference("RestoreBackup");
        if (restoreBackupPreference != null) {
            restoreBackupPreference.setOnPreferenceClickListener(preference -> {
                startRestoreBackup();
                return true;
            });
        }

        Preference subscriptionKeyPreference = findPreference("SubscriptionKey");
        if (subscriptionKeyPreference != null) {
            subscriptionKeyPreference.setOnPreferenceChangeListener((preference, newValue) -> {
                String value = newValue == null ? "" : newValue.toString().trim();
                preference.setSummary(isMissingKey(value)
                        ? getString(R.string.subKey_summary_unset)
                        : getString(R.string.subKey_summary_set));
                return true;
            });
        }
        Preference azureRegionPreference = findPreference("AzureRegion");
        if (azureRegionPreference != null) {
            azureRegionPreference.setOnPreferenceChangeListener((preference, newValue) -> {
                String value = newValue == null ? "" : newValue.toString().trim();
                preference.setSummary(value.isEmpty()
                        ? getString(R.string.azureRegion_summary_global)
                        : getString(R.string.azureRegion_summary_value, value));
                return true;
            });
        }
        Preference testAzurePreference = findPreference("TestAzureConnection");
        if (testAzurePreference != null) {
            testAzurePreference.setOnPreferenceClickListener(preference -> {
                testAzureConnection();
                return true;
            });
        }

        /* Recreate the activity when the appearance changes so the new theme
           (and AMOLED surfaces) apply immediately. The value is committed
           synchronously first: recreate() before the write lands makes the new
           activity read the previous theme and stay in it. */
        Preference themePreference = findPreference(ThemeManager.KEY);
        if (themePreference != null) {
            themePreference.setOnPreferenceChangeListener((preference, newValue) -> {
                preference.getPreferenceManager().getSharedPreferences().edit()
                        .putString(ThemeManager.KEY, (String) newValue).commit();
                new android.os.Handler(android.os.Looper.getMainLooper()).post(() -> {
                    if (getActivity() != null) {
                        getActivity().recreate();
                    }
                });
                return true;
            });
        }

        handleSubProviderChange();
        ListPreference translatorProvider = findPreference("TranslatorProvider");
        assert translatorProvider != null;
        String translatorProviderSelected = translatorProvider.getValue();
        handleProviderChange(translatorProviderSelected);
        sortListPreferenceByEntries("TranslateFromLanguage");
        sortListPreferenceByEntries("TranslateToLanguage");

        translatorProvider.setOnPreferenceChangeListener(new Preference.OnPreferenceChangeListener() {
            @Override
            public boolean onPreferenceChange(Preference preference, Object newValue) {
                String translatorProvider = (String) newValue;
                handleProviderChange(translatorProvider);
                sortListPreferenceByEntries("TranslateFromLanguage");
                sortListPreferenceByEntries("TranslateToLanguage");
                return true;
            }
        });

        ListPreference translateFromLanguage = findPreference("TranslateFromLanguage");
        ListPreference translateToLanguage = findPreference("TranslateToLanguage");
        assert translateFromLanguage != null;
        assert translateToLanguage != null;
        translateFromLanguage.setOnPreferenceChangeListener(new Preference.OnPreferenceChangeListener() {
            @Override
            public boolean onPreferenceChange(Preference preference, Object newValue) {
                String translateLanguageSelected = (String) newValue;
                downloadModel(translateLanguageSelected, true);
                return true;
            }
        });

        translateToLanguage.setOnPreferenceChangeListener(new Preference.OnPreferenceChangeListener() {
            @Override
            public boolean onPreferenceChange(Preference preference, Object newValue) {
                String translateLanguageSelected = (String) newValue;
                downloadModel(translateLanguageSelected, false);
                return true;
            }
        });
    }

    @Override
    public void onResume() {
        super.onResume();
        updateAzureSummaries();
        updateBackupSummaries();
    }

    @Override
    public void onPause() {
        super.onPause();
        /* MODE_WORLD_READABLE is gone on Android 7+, so the prefs file is
           widened by hand after edits flush - otherwise XSharedPreferences in
           hooked apps cannot read the new values. */
        sharedPrefUtils.makeWorldReadable(getContext(), "AllTransPref");
    }

    //TODO: Check this does not mess things up.
    @Override
    public void onSaveInstanceState(@NonNull final Bundle outState) {
        setTargetFragment(null, -1);
    }
}
