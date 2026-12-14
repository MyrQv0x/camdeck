// SPDX-License-Identifier: GPL-3.0-or-later
// Part of CamDeck: the camera settings that the upstream scrcpy server does not expose.
package com.genymobile.scrcpy.video;

import com.genymobile.scrcpy.model.Size;
import com.genymobile.scrcpy.util.Ln;

import android.graphics.Rect;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.params.ColorSpaceTransform;
import android.hardware.camera2.params.MeteringRectangle;
import android.hardware.camera2.params.RggbChannelVector;
import android.util.Range;
import android.util.Rational;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

public final class CameraControls {

    // Setting ids, shared with camdeck/protocol.py
    static final int FOCUS_DISTANCE = 1; // diopters x 1000
    static final int FOCUS_POINT = 2; // x << 16 | y, each 0..65535 across the captured image
    static final int EXPOSURE_TIME = 3; // nanoseconds
    static final int ISO = 4;
    static final int EV = 5; // compensation steps
    static final int AE_LOCK = 6;
    static final int AWB_MODE = 7;
    static final int AWB_LOCK = 8;
    static final int RED_GAIN = 9; // x 1000
    static final int BLUE_GAIN = 10; // x 1000
    static final int ANTIBANDING = 11;
    static final int OIS = 12;
    static final int STABILIZATION = 13;
    static final int NOISE_REDUCTION = 14;
    static final int EDGE = 15;
    static final int ZOOM = 16; // x 1000
    static final int TORCH = 17;

    static final long UNSET = Long.MIN_VALUE; // back to the camera's own choice

    // Written by the control thread, read by the camera thread
    private final Map<Integer, Long> values = new ConcurrentHashMap<>();
    // Camera thread only: the last colour matrix picked by auto white balance
    private ColorSpaceTransform colorTransform;

    // A lock asked for during manual gains has to wait until auto white balance has taken over again,
    // or it would freeze the manual colours. Some phones never report CONVERGED, hence the limit.
    private static final int SETTLE_FRAMES = 60;
    private static final long REPORT_NANOS = 500_000_000L;
    // Camera thread only: results still to wait for, and when the values were last reported
    private int balanceSettling;
    private long reported;

    void set(int id, long value) {
        if (value == UNSET) {
            values.remove(id);
        } else {
            values.put(id, value);
        }
    }

    /** Returns true when a held back lock may be applied now, so the request must be built again. */
    boolean observe(CaptureResult result) {
        report(result);
        boolean held = balanceSettling > 0;
        Integer awb = result.get(CaptureResult.CONTROL_AWB_MODE);
        if (awb != null && awb == CameraMetadata.CONTROL_AWB_MODE_OFF) {
            balanceSettling = SETTLE_FRAMES;
        } else if (awb != null) {
            ColorSpaceTransform transform = result.get(CaptureResult.COLOR_CORRECTION_TRANSFORM);
            if (transform != null) {
                colorTransform = transform;
            }
            if (held) {
                Integer state = result.get(CaptureResult.CONTROL_AWB_STATE);
                boolean converged = state != null && state == CameraMetadata.CONTROL_AWB_STATE_CONVERGED;
                balanceSettling = converged ? 0 : balanceSettling - 1;
            }
        }
        return held && balanceSettling == 0 && values.containsKey(AWB_LOCK);
    }

    // The client starts manual control from these values
    private void report(CaptureResult result) {
        Long now = result.get(CaptureResult.SENSOR_TIMESTAMP);
        Long time = result.get(CaptureResult.SENSOR_EXPOSURE_TIME);
        Integer iso = result.get(CaptureResult.SENSOR_SENSITIVITY);
        if (now == null || time == null || iso == null || now - reported < REPORT_NANOS) {
            return;
        }
        reported = now;
        // Auto exposure may brighten the picture after the sensor; manual exposure does not
        Integer boost = result.get(CaptureResult.CONTROL_POST_RAW_SENSITIVITY_BOOST);
        int sensitivity = boost == null ? iso : iso * boost / 100;
        RggbChannelVector gains = result.get(CaptureResult.COLOR_CORRECTION_GAINS);
        float green = gains == null ? 0 : (gains.getGreenEven() + gains.getGreenOdd()) / 2;
        int red = green > 0 ? Math.round(gains.getRed() / green * 1000) : 0;
        int blue = green > 0 ? Math.round(gains.getBlue() / green * 1000) : 0;
        Ln.i("measured=" + time + " " + sensitivity + " " + red + " " + blue);
    }

    void apply(CaptureRequest.Builder request, CameraCharacteristics characteristics, Size captureSize, int fps, boolean highSpeed) {
        Long torch = values.get(TORCH);
        if (torch != null) {
            request.set(CaptureRequest.FLASH_MODE, torch != 0 ? CaptureRequest.FLASH_MODE_TORCH : CaptureRequest.FLASH_MODE_OFF);
        }
        Long zoom = values.get(ZOOM);
        if (zoom != null) {
            request.set(CaptureRequest.CONTROL_ZOOM_RATIO, zoom / 1000f);
        }
        if (highSpeed) {
            return; // constrained high speed sessions reject most settings
        }
        applyFocus(request, characteristics, captureSize);
        applyExposure(request, fps);
        applyColor(request);
        setInt(request, CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE, OIS);
        setInt(request, CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE, STABILIZATION);
        setInt(request, CaptureRequest.NOISE_REDUCTION_MODE, NOISE_REDUCTION);
        setInt(request, CaptureRequest.EDGE_MODE, EDGE);
    }

    private void setInt(CaptureRequest.Builder request, CaptureRequest.Key<Integer> key, int id) {
        Long value = values.get(id);
        if (value != null) {
            request.set(key, value.intValue());
        }
    }

    private void applyFocus(CaptureRequest.Builder request, CameraCharacteristics characteristics, Size captureSize) {
        Long distance = values.get(FOCUS_DISTANCE);
        Long point = values.get(FOCUS_POINT);
        if (distance != null) {
            request.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_OFF);
            request.set(CaptureRequest.LENS_FOCUS_DISTANCE, distance / 1000f);
        } else if (point != null && characteristics != null) {
            MeteringRectangle[] regions = {region(characteristics, captureSize, (point >> 16) / 65535f, (point & 0xffff) / 65535f)};
            request.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_AUTO);
            request.set(CaptureRequest.CONTROL_AF_REGIONS, regions);
            request.set(CaptureRequest.CONTROL_AE_REGIONS, regions);
        }
    }

    // A square around the point. The captured image is the centre crop of the sensor's active array.
    private static MeteringRectangle region(CameraCharacteristics characteristics, Size captureSize, float u, float v) {
        Rect active = characteristics.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
        float ratio = (float) captureSize.getWidth() / captureSize.getHeight();
        int width = active.width();
        int height = active.height();
        if ((float) width / height > ratio) {
            width = Math.round(height * ratio);
        } else {
            height = Math.round(width / ratio);
        }
        int side = width / 10;
        int x = (active.width() - width) / 2 + Math.round(u * width) - side / 2;
        int y = (active.height() - height) / 2 + Math.round(v * height) - side / 2;
        x = Math.max(0, Math.min(x, active.width() - side - 1));
        y = Math.max(0, Math.min(y, active.height() - side - 1));
        return new MeteringRectangle(x, y, side, side, MeteringRectangle.METERING_WEIGHT_MAX);
    }

    private void applyExposure(CaptureRequest.Builder request, int fps) {
        Long time = values.get(EXPOSURE_TIME);
        Long iso = values.get(ISO);
        // Both or nothing: they arrive one after the other, and a guess for the missing one would flash
        if (time != null && iso != null) {
            long frame = 1_000_000_000L / (fps > 0 ? fps : 30);
            request.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_OFF);
            request.set(CaptureRequest.SENSOR_EXPOSURE_TIME, time);
            request.set(CaptureRequest.SENSOR_SENSITIVITY, iso.intValue());
            // With auto exposure off the frame rate range is ignored, so set the frame length here
            request.set(CaptureRequest.SENSOR_FRAME_DURATION, Math.max(frame, time));
        }
        setInt(request, CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, EV);
        setInt(request, CaptureRequest.CONTROL_AE_ANTIBANDING_MODE, ANTIBANDING);
        Long lock = values.get(AE_LOCK);
        if (lock != null) {
            request.set(CaptureRequest.CONTROL_AE_LOCK, lock != 0);
        }
    }

    private void applyColor(CaptureRequest.Builder request) {
        Long red = values.get(RED_GAIN);
        Long blue = values.get(BLUE_GAIN);
        if (red != null && blue != null) {
            request.set(CaptureRequest.CONTROL_AWB_MODE, CaptureRequest.CONTROL_AWB_MODE_OFF);
            request.set(CaptureRequest.COLOR_CORRECTION_MODE, CaptureRequest.COLOR_CORRECTION_MODE_TRANSFORM_MATRIX);
            request.set(CaptureRequest.COLOR_CORRECTION_GAINS, new RggbChannelVector(red / 1000f, 1, 1, blue / 1000f));
            if (colorTransform != null) {
                request.set(CaptureRequest.COLOR_CORRECTION_TRANSFORM, colorTransform);
            }
        } else {
            setInt(request, CaptureRequest.CONTROL_AWB_MODE, AWB_MODE);
        }
        Long lock = values.get(AWB_LOCK);
        if (lock != null) {
            request.set(CaptureRequest.CONTROL_AWB_LOCK, lock != 0 && balanceSettling == 0);
        }
    }

    /** One line of JSON saying what the camera allows, for the client to build its controls from. */
    public static String describe(CameraCharacteristics characteristics) {
        JSONObject json = new JSONObject();
        try {
            Float focus = characteristics.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
            Integer regions = characteristics.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AF);
            json.put("focus_max", focus == null ? 0 : focus.doubleValue());
            json.put("focus_point", regions != null && regions > 0);
            int[] capabilities = characteristics.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES);
            if (contains(capabilities, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR)) {
                putRange(json, "exposure", characteristics.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE));
                putRange(json, "iso", characteristics.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE));
            }
            json.put("manual_wb", contains(capabilities, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_POST_PROCESSING));
            putRange(json, "ev", characteristics.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE));
            Rational step = characteristics.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_STEP);
            json.put("ev_step", step == null ? 0 : step.doubleValue());
            json.put("ae_lock", Boolean.TRUE.equals(characteristics.get(CameraCharacteristics.CONTROL_AE_LOCK_AVAILABLE)));
            json.put("awb_lock", Boolean.TRUE.equals(characteristics.get(CameraCharacteristics.CONTROL_AWB_LOCK_AVAILABLE)));
            putModes(json, "awb", characteristics.get(CameraCharacteristics.CONTROL_AWB_AVAILABLE_MODES));
            putModes(json, "antibanding", characteristics.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_ANTIBANDING_MODES));
            putModes(json, "ois", characteristics.get(CameraCharacteristics.LENS_INFO_AVAILABLE_OPTICAL_STABILIZATION));
            putModes(json, "stabilization", characteristics.get(CameraCharacteristics.CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES));
            putModes(json, "noise_reduction",
                    characteristics.get(CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES));
            putModes(json, "edge", characteristics.get(CameraCharacteristics.EDGE_AVAILABLE_EDGE_MODES));
        } catch (JSONException e) {
            throw new AssertionError(e); // only thrown for non-finite numbers
        }
        return json.toString();
    }

    private static boolean contains(int[] values, int wanted) {
        if (values != null) {
            for (int value : values) {
                if (value == wanted) {
                    return true;
                }
            }
        }
        return false;
    }

    private static void putRange(JSONObject json, String name, Range<?> range) throws JSONException {
        if (range != null) {
            json.put(name, new JSONArray().put(range.getLower()).put(range.getUpper()));
        }
    }

    private static void putModes(JSONObject json, String name, int[] modes) throws JSONException {
        JSONArray array = new JSONArray();
        if (modes != null) {
            for (int mode : modes) {
                array.put(mode);
            }
        }
        json.put(name, array);
    }
}
