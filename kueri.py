# =============================================================================
# kueri.py — Kueri pencarian SLR (dibaca otomatis oleh slr_fetch.py)
# Sumber kata kunci: Kata Kunci baru.txt
# =============================================================================

TAHUN_MULAI = 2021
TAHUN_AKHIR = 2026

# --- Scopus (LIMIT-TO tidak berlaku di API; pakai DOCTYPE() dan LANGUAGE()) ---
SCOPUS = (
    'TITLE-ABS-KEY(('
    '"rice yield" OR "paddy yield" OR "rice grain yield"'
    ') AND ('
    '"XGBoost" OR "extreme gradient boosting" OR "LightGBM" OR "CatBoost"'
    ') AND ('
    '"machine learning" OR "Random Forest" OR "Support Vector Machine" OR "deep learning" OR "ensemble learning"'
    ') AND ('
    '"RMSE" OR "R2" OR "MAE" OR "MAPE" OR "prediction accuracy"'
    ') AND ('
    '"yield prediction" OR "yield estimation" OR "yield forecasting"'
    ')) AND (DOCTYPE(ar) OR DOCTYPE(cp)) AND LANGUAGE(english)'
)

# --- Web of Science (TS = Topic) ---
WOS = (
    'TS=("rice yield" OR "paddy yield" OR "rice grain yield") '
    'AND TS=("XGBoost" OR "extreme gradient boosting" OR "LightGBM" OR "CatBoost") '
    'AND TS=("machine learning" OR "Random Forest" OR "Support Vector Machine" OR "deep learning" OR "ensemble learning") '
    'AND TS=("RMSE" OR "R2" OR "MAE" OR "MAPE" OR "prediction accuracy") '
    'AND TS=("yield prediction" OR "yield estimation" OR "yield forecasting")'
)

# --- ScienceDirect: field "title" (judul) AND "qs" (isi lengkap), masing-masing maks 250 karakter.
SCIENCEDIRECT = [
    {
        "title": (
            '("rice yield" OR "paddy yield" OR "rice grain yield") AND '
            '("prediction" OR "estimation" OR "forecasting")'
        ),
        "qs": (
            '("XGBoost" OR "LightGBM" OR "CatBoost") AND '
            '("machine learning" OR "Random Forest" OR "deep learning") AND '
            '("RMSE" OR "R2" OR "MAE")'
        ),
    },
    {
        "title": (
            '("rice" OR "paddy") AND ("yield prediction" OR "yield estimation" OR "yield forecasting")'
        ),
        "qs": (
            '("XGBoost" OR "extreme gradient boosting" OR "LightGBM") AND '
            '("Random Forest" OR "machine learning") AND '
            '("RMSE" OR "R2" OR "MAE")'
        ),
    },
]
