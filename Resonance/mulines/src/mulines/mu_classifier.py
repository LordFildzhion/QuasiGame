import resonance
from resonance import input
from resonance.pipe import (
    spatial,
    sosfilt,
    windowizer,
    transform_to_channels,
    csp_features
)
import numpy as np
import json
import math
from scipy.special import expit



def load_params(json_filename):
    with open(json_filename, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    return data

EEG_CHANNELS = [ 2,  3,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19,
       20, 21, 22, 23, 24, 25, 26, 28, 29, 32, 33, 35, 36, 37, 38, 39, 40,
       41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57,
       58, 59, 60, 62, 63]

def pipeline(filename_json):
    raw_signal = input(0)

    params = load_params(filename_json)

    try:
        fs = float(params["fs"])
        components = int(params["n_components"])
        spatial_weights = np.asarray(params["spatialW"], dtype=np.float64)
        lda_weights = np.asarray(params["w_lda"], dtype=np.float64).reshape(-1)
        bias = float(np.asarray(params["b_lda"]).item())
        basic_sos = np.asarray(params["sos_basic"], dtype=np.float64)
        mu_sos = None if params.get("sos") is None else np.asarray(params["sos"], dtype=np.float64)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid CSP/LDA model parameters") from exc
    if not math.isfinite(fs) or fs <= 0 or not math.isclose(raw_signal.SI.samplingRate, fs, rel_tol=0, abs_tol=0.01):
        raise ValueError("Input sampling rate must match the trained EEG model")
    if components <= 0 or components != params["n_components"]:
        raise ValueError("n_components must be a positive integer")
    if spatial_weights.shape != (len(EEG_CHANNELS), components) or lda_weights.shape != (components,):
        raise ValueError("CSP/LDA model dimensions do not match selected channels/components")
    if not (np.isfinite(spatial_weights).all() and np.isfinite(lda_weights).all() and math.isfinite(bias)):
        raise ValueError("CSP/LDA model contains NaN/Inf")
    for sos in (basic_sos, mu_sos):
        if sos is not None and (sos.ndim != 2 or sos.shape[0] == 0 or sos.shape[1] != 6
                                or not np.isfinite(sos).all() or not np.all(sos[:, 3] == 1)):
            raise ValueError("Filter coefficients must be finite SOS rows with a0=1")
    
    n_ch = raw_signal.SI.channels
    if n_ch <= max(EEG_CHANNELS):
        raise ValueError("Input stream does not contain all channels required by the EEG model")
    spatial_transformation = np.zeros((n_ch, components), dtype=np.float64)
    spatial_transformation[EEG_CHANNELS] = spatial_weights * 1e6
    
    rearranged = spatial(raw_signal, spatial_transformation)
    
    filtered = sosfilt(rearranged, np.ascontiguousarray(basic_sos))
    
    if mu_sos is not None:
        filtered = sosfilt(filtered, np.ascontiguousarray(mu_sos))
    
    window_sec = 1.0
    step_sec = 0.1

    window_length = int(window_sec * fs)
    step = int(step_sec * fs)


    windowized = windowizer(filtered, window_length, step)
    
    features = csp_features(windowized, channels=components)
    
    
    def apply_lda_raw(wnd):
        features = np.asarray(wnd, dtype=np.float64)
        if not np.isfinite(features).all():
            return float("nan")
        score_raw = features @ lda_weights + bias
        return expit(-score_raw) if np.isfinite(score_raw).all() else float("nan")
    
    classified_raw = transform_to_channels(features, apply_lda_raw)
    resonance.createOutput(classified_raw, "probability")

    
    def apply_lda(wnd):
        features = np.asarray(wnd, dtype=np.float64)
        if not np.isfinite(features).all():
            return float("nan")
        score_raw = float(np.asarray(features @ lda_weights + bias).item())
        return int(score_raw < 0) if math.isfinite(score_raw) else float("nan")

    classified = transform_to_channels(features, apply_lda)
    resonance.createOutput(classified, "lda_decision")
