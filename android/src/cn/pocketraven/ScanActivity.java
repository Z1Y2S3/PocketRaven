package cn.pocketraven;

import android.app.Activity;
import android.content.Intent;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import com.google.zxing.*;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

@SuppressWarnings("deprecation")
public final class ScanActivity extends Activity implements SurfaceHolder.Callback {
  Camera camera;
  final ExecutorService decoder = Executors.newSingleThreadExecutor();
  final AtomicBoolean busy = new AtomicBoolean(false);

  @Override
  public void onCreate(Bundle state) {
    super.onCreate(state);
    SurfaceView surface = new SurfaceView(this);
    surface.getHolder().addCallback(this);
    setContentView(surface);
  }

  @Override
  public void surfaceCreated(SurfaceHolder h) {
    try {
      camera = Camera.open();
      camera.setPreviewDisplay(h);
      camera.setDisplayOrientation(90);
      Camera.Parameters p = camera.getParameters();
      if (p.getSupportedFocusModes().contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
        p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
        camera.setParameters(p);
      }
      Camera.Size size = p.getPreviewSize();
      camera.setPreviewCallback(
          (data, c) -> {
            if (data == null || !busy.compareAndSet(false, true)) return;
            decoder.execute(
                () -> {
                  try {
                    PlanarYUVLuminanceSource src =
                        new PlanarYUVLuminanceSource(
                            data, size.width, size.height, 0, 0, size.width, size.height, false);
                    String text =
                        new QRCodeReader()
                            .decode(new BinaryBitmap(new HybridBinarizer(src)))
                            .getText();
                    runOnUiThread(
                        () -> {
                          setResult(RESULT_OK, new Intent().putExtra("qr", text));
                          finish();
                        });
                  } catch (Exception ignored) {
                    busy.set(false);
                  }
                });
          });
      camera.startPreview();
    } catch (Exception e) {
      finish();
    }
  }

  @Override
  public void surfaceChanged(SurfaceHolder h, int f, int w, int v) {}

  @Override
  public void surfaceDestroyed(SurfaceHolder h) {
    release();
  }

  private void release() {
    if (camera != null) {
      camera.setPreviewCallback(null);
      camera.release();
      camera = null;
    }
  }

  @Override
  public void onPause() {
    release();
    super.onPause();
    finish();
  }

  @Override
  public void onDestroy() {
    decoder.shutdown();
    super.onDestroy();
  }
}
