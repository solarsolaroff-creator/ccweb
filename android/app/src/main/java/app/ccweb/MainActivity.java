package app.ccweb;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

/**
 * ccapp — обёртка ccweb для Android.
 * При первом запуске спрашивает адрес сервера и запоминает его.
 */
public class MainActivity extends Activity {

    private static final String PREFS = "ccapp";
    private static final String KEY_URL = "server_url";
    private static final String DEFAULT_URL = "https://ccweb-production-a936ebd0.up.railway.app";

    private WebView web;
    private ProgressBar bar;
    private SharedPreferences prefs;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#141218"));

        web = new WebView(this);
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setLoadWithOverviewMode(true);
        ws.setUseWideViewPort(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setCacheMode(WebSettings.LOAD_DEFAULT);
        web.setBackgroundColor(Color.parseColor("#141218"));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String url) {
                if (url.startsWith("http://") || url.startsWith("https://")) {
                    return false;
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                if (bar != null) bar.setVisibility(View.GONE);
            }
        });
        web.setWebChromeClient(new WebChromeClient());
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setIndeterminate(true);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 8, Gravity.TOP);
        bar.setLayoutParams(lp);
        bar.setVisibility(View.GONE);
        root.addView(bar);

        setContentView(root);

        String saved = prefs.getString(KEY_URL, "");
        if (saved.isEmpty()) {
            // сразу открываем развёрнутый ccweb, адрес можно сменить долгим нажатием Назад
            prefs.edit().putString(KEY_URL, DEFAULT_URL).apply();
            load(DEFAULT_URL);
        } else {
            load(saved);
        }
    }

    private void load(String url) {
        if (bar != null) bar.setVisibility(View.VISIBLE);
        web.loadUrl(url);
    }

    private void askUrl() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = Math.round(20 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad, pad, 0);

        TextView hint = new TextView(this);
        hint.setText("Адрес ccweb (можно сменить позже долгим нажатием Назад):");
        hint.setTextSize(14);
        hint.setPadding(0, 0, 0, pad / 2);
        box.addView(hint);

        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setSingleLine(true);
        input.setHint("https://…");
        String saved = prefs.getString(KEY_URL, DEFAULT_URL);
        if (!saved.isEmpty()) input.setText(saved);
        box.addView(input);

        AlertDialog dlg = new AlertDialog.Builder(this)
                .setTitle("ccapp")
                .setView(box)
                .setCancelable(false)
                .setPositiveButton("Открыть", null)
                .setNegativeButton("Выйти", (d, w) -> finish())
                .create();
        dlg.setOnShowListener(d -> {
            Button ok = dlg.getButton(AlertDialog.BUTTON_POSITIVE);
            ok.setOnClickListener(v -> {
                String url = normalize(input.getText().toString());
                if (url == null) {
                    Toast.makeText(this, "Нужен адрес вида https://…", Toast.LENGTH_SHORT).show();
                    return;
                }
                prefs.edit().putString(KEY_URL, url).apply();
                dlg.dismiss();
                load(url);
            });
        });
        Window w = dlg.getWindow();
        if (w != null) w.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE);
        dlg.show();
    }

    private String normalize(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) return null;
        if (!s.startsWith("http://") && !s.startsWith("https://")) {
            s = "https://" + s;
        }
        while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        return s.matches("^https?://[^\\s/]+.*$") ? s : null;
    }

    @Override
    public boolean onKeyDown(int code, KeyEvent e) {
        // долгое нажатие «Назад» — сменить адрес сервера
        if (code == KeyEvent.KEYCODE_BACK && e.isLongPress()) {
            askUrl();
            return true;
        }
        if (code == KeyEvent.KEYCODE_BACK && web != null && web.canGoBack()) {
            web.goBack();
            return true;
        }
        if (code == KeyEvent.KEYCODE_MENU) {
            askUrl();
            return true;
        }
        return super.onKeyDown(code, e);
    }
}
