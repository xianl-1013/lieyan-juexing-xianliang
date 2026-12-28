package local.xianliang.lyjx;

import android.app.Activity;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import android.webkit.MimeTypeMap;
import java.util.Collections;

public final class GameActivity extends Activity {
    private static final String HOME = "http://127.0.0.1:18390/";
    private WebView game;
    private LinearLayout offline;

    private static boolean isLocal(Uri uri) {
        return "http".equals(uri.getScheme()) && "127.0.0.1".equals(uri.getHost())
                && uri.getPort() == 18390 && uri.getUserInfo() == null;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xff141012);
        game = new WebView(this);
        game.setBackgroundColor(0xff141012);
        game.getSettings().setJavaScriptEnabled(true);
        game.getSettings().setDomStorageEnabled(true);
        game.getSettings().setAllowFileAccess(false);
        game.getSettings().setAllowContentAccess(false);
        game.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (request.isForMainFrame() && "lyjx-local://exit".equals(request.getUrl().toString())) {
                    finish();
                    return true;
                }
                return !isLocal(request.getUrl());
            }

            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                if (isLocal(request.getUrl())) {
                    String path = request.getUrl().getEncodedPath();
                    if ("/".equals(path)) path = "/index.html";
                    if ("GET".equals(request.getMethod()) && path != null && !path.contains("..")
                            && path.matches("/[a-zA-Z0-9_./-]+")) {
                        try {
                            InputStream data = getAssets().open("web" + path);
                            String ext = MimeTypeMap.getFileExtensionFromUrl(path);
                            String mime = "js".equals(ext) ? "text/javascript" :
                                    MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
                            return new WebResourceResponse(mime == null ? "application/octet-stream" : mime,
                                    null, data);
                        } catch (IOException missing) {
                            // Game data and session requests continue to the loopback server.
                        }
                    }
                    return null;
                }
                return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
                        Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
            }

            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) showOffline();
            }

            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse error) {
                if (request.isForMainFrame()) showOffline();
            }
        });
        root.addView(game);

        offline = new LinearLayout(this);
        offline.setGravity(Gravity.CENTER);
        offline.setOrientation(LinearLayout.VERTICAL);
        int padding = (int) (24 * getResources().getDisplayMetrics().density);
        offline.setPadding(padding, padding, padding, padding);
        TextView message = new TextView(this);
        message.setText("暂时连不上本地游戏服务\n请在电脑上启动游戏服务，并连接 MuMu 模拟器。");
        message.setTextColor(0xfff5e2bd);
        message.setTextSize(18);
        message.setGravity(Gravity.CENTER);
        offline.addView(message);
        Button retry = new Button(this);
        retry.setText("重新连接");
        retry.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View view) {
                connect();
            }
        });
        offline.addView(retry);
        root.addView(offline);
        setContentView(root);
        connect();
    }

    private void connect() {
        offline.setVisibility(View.GONE);
        game.setVisibility(View.VISIBLE);
        game.requestFocus();
        game.loadUrl(HOME);
    }

    private void showOffline() {
        game.setVisibility(View.GONE);
        offline.setVisibility(View.VISIBLE);
    }

    @Override protected void onDestroy() {
        ((FrameLayout) game.getParent()).removeView(game);
        game.destroy();
        super.onDestroy();
    }
}
