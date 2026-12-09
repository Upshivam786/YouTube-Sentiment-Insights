"""Tests for the shared, side-effect-free preprocessing module.

These tests prove that ``src.features.text_preprocessing.preprocess_comment``
produces exactly the same output as the training-time implementation in
``src.data.data_preprocessing`` (which is not modified).

No network, MLflow, GCP or Kubernetes access is required. The NLTK
``stopwords`` and ``wordnet`` corpora must be installed locally.
"""

import hashlib
import importlib
import logging
import subprocess
import sys
import textwrap
from pathlib import Path

import pandas as pd
import pytest

from src.features import text_preprocessing as tp
from src.features.text_preprocessing import (
    NLTKResourceError,
    ensure_nltk_resources,
    get_stop_words,
    preprocess_comment,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Fingerprint of NLTK's English stopword list used to build the training data
# (sorted words joined by "\n", SHA-256).
EXPECTED_STOPWORD_COUNT = 198
EXPECTED_STOPWORD_SHA256 = (
    "47608d511aa4fec95139d41e487109ab4a260313745d397210dbf966b1d3c225"
)

# Expected outputs captured from the unchanged training implementation
# (src/data/data_preprocessing.py::preprocess_comment).
GOLDEN_CASES = [
    ("This video is NOT good!!", "video not good!!"),
    ("I don't like it.", "dont like it."),
    ("Was it worth it? Yes", "worth it? yes"),
    ("Awesome 😍🔥 video", "awesome video"),
    ("यह वीडियो अच्छा है", ""),
    ("Check https://youtu.be/abc123", "check httpsyoutu.beabc123"),
    ("line1\nline2\ttab", "line1 line2 tab"),
    ("   ", ""),
    ("The cats were running faster than the dogs", "cat running faster dog"),
    (
        "No, but I am not sure yet; however it works",
        "no, but not sure yet however work",
    ),
    ("Café naïve résumé", "caf nave rsum"),
    ("I LOVE THIS!!! 10/10 would watch again", "love this!!! 1010 would watch"),
    ("@user #blessed $100 & more", "user blessed 100"),
    ("  leading and trailing  ", "leading trailing"),
    ("😍🔥", ""),
    ("", ""),
]

# Broader edge cases compared directly against the training implementation.
PARITY_CASES = [case for case, _ in GOLDEN_CASES] + [
    "This is the BEST tutorial I've ever seen",
    "Worst. Video. Ever.",
    "meh... it's okay I guess",
    "Not bad, not great",
    "I wasn't expecting this to be so good",
    "Thank you so much!! ❤️❤️",
    "1:23 is my favourite part",
    "Who's watching in 2024?",
    "U r the GOAT 🐐",
    "the the the a an",
    "Running runs ran runner",
    "multiple\n\nnewlines\r\nand\rcarriage returns",
    "tabs\tand non-breaking spaces",
    "MiXeD CaSe WoRdS",
    "😂😂😂 lol",
    "Muy bueno el video, gracias!",
    "Это отличное видео",
    "素晴らしい",
    "email me at test@example.com",
    "<b>html</b> &amp; entities",
    "!!!???...,,,",
    "a" * 500,
    "word " * 200,
    None,
    123,
]


@pytest.fixture(scope="module")
def training_preprocess(tmp_path_factory):
    """Import the unchanged training preprocessing function safely.

    The training module downloads NLTK data and opens a log file when it is
    imported. Downloads are blocked and the import runs from a temporary
    directory so the test has no network or repository side effects.
    """
    tmp_dir = tmp_path_factory.mktemp("training_import")
    module_name = "src.data.data_preprocessing"
    module_logger = logging.getLogger("data_preprocessing")
    handlers_before = list(module_logger.handlers)

    with pytest.MonkeyPatch.context() as mp:
        import nltk

        mp.setattr(nltk, "download", lambda *args, **kwargs: True)
        mp.chdir(tmp_dir)
        sys.modules.pop(module_name, None)
        module = importlib.import_module(module_name)

    yield module.preprocess_comment

    # Remove the handlers the training module registered at import time.
    for handler in list(module_logger.handlers):
        if handler not in handlers_before:
            module_logger.removeHandler(handler)
            handler.close()


# ----------------------------------------------------------------------
# Golden examples
# ----------------------------------------------------------------------


@pytest.mark.parametrize("text, expected", GOLDEN_CASES)
def test_golden_examples(text, expected):
    assert preprocess_comment(text) == expected


# ----------------------------------------------------------------------
# Exact parity with the training implementation
# ----------------------------------------------------------------------


@pytest.mark.parametrize("text", PARITY_CASES)
def test_parity_with_training_function(training_preprocess, text):
    assert preprocess_comment(text) == training_preprocess(text)


def test_golden_examples_match_training_function(training_preprocess):
    for text, expected in GOLDEN_CASES:
        assert training_preprocess(text) == expected


def test_cached_output_is_stable_across_repeated_calls(training_preprocess):
    for _ in range(3):
        for text in PARITY_CASES:
            assert preprocess_comment(text) == training_preprocess(text)


# ----------------------------------------------------------------------
# Dataset parity (only when DVC-tracked data is available locally)
# ----------------------------------------------------------------------

DATA_DIR = PROJECT_ROOT / "data"


@pytest.mark.parametrize("split", ["train", "test"])
def test_dataset_parity(split):
    raw_path = DATA_DIR / "raw" / f"{split}.csv"
    interim_path = DATA_DIR / "interim" / f"{split}_processed.csv"

    if not raw_path.exists() or not interim_path.exists():
        pytest.skip(f"DVC data for '{split}' split is not available locally")

    raw = pd.read_csv(raw_path)
    interim = pd.read_csv(interim_path)

    assert len(raw) == len(interim)
    assert (raw["category"].values == interim["category"].values).all()

    # CSV round-trips turn empty strings into NaN, as in training.
    actual = raw["clean_comment"].apply(preprocess_comment).fillna("")
    expected = interim["clean_comment"].fillna("")

    mismatches = (actual.values != expected.values).nonzero()[0]
    assert len(mismatches) == 0, (
        f"{len(mismatches)} of {len(raw)} rows differ; first at row {mismatches[0]}"
    )


# ----------------------------------------------------------------------
# Stopword fingerprint and negation preservation
# ----------------------------------------------------------------------


def test_stopword_fingerprint():
    from nltk.corpus import stopwords

    words = sorted(stopwords.words("english"))
    digest = hashlib.sha256("\n".join(words).encode()).hexdigest()

    assert len(words) == EXPECTED_STOPWORD_COUNT
    assert digest == EXPECTED_STOPWORD_SHA256


def test_sentiment_words_are_retained():
    stop_words = get_stop_words()

    for word in ["not", "but", "however", "no", "yet"]:
        assert word not in stop_words

    assert preprocess_comment("not no but however yet") == "not no but however yet"


def test_effective_stopword_set_size():
    # 198 NLTK stopwords minus the three retained words present in the list
    # ("not", "but", "no"); "however" and "yet" are not in NLTK's list.
    assert len(get_stop_words()) == EXPECTED_STOPWORD_COUNT - 3


# ----------------------------------------------------------------------
# No import-time side effects
# ----------------------------------------------------------------------


def _run_python(code, cwd, env_extra=None):
    import os

    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_import_has_no_side_effects(tmp_path):
    code = """
        import logging, os
        import nltk, nltk.downloader

        def _blocked(*args, **kwargs):
            raise AssertionError("NLTK download attempted during import")

        nltk.download = _blocked
        nltk.downloader.Downloader.download = _blocked

        def handler_snapshot():
            loggers = [logging.getLogger()] + [
                logger for logger in logging.Logger.manager.loggerDict.values()
                if isinstance(logger, logging.Logger)
            ]
            return {id(h) for logger in loggers for h in logger.handlers}

        handlers_before = handler_snapshot()
        files_before = set(os.listdir("."))

        import src.features.text_preprocessing as tp

        assert handler_snapshot() == handlers_before, "logging handlers added"
        assert set(os.listdir(".")) == files_before, "files created in cwd"

        # Lazy resources still work afterwards, without downloading.
        assert tp.preprocess_comment("This video is NOT good!!") == "video not good!!"
        assert set(os.listdir(".")) == files_before, "files created on first use"
        print("OK")
    """
    result = _run_python(code, cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "OK"
    assert list(tmp_path.iterdir()) == []


# ----------------------------------------------------------------------
# Resource verification
# ----------------------------------------------------------------------


def test_ensure_nltk_resources_passes_when_installed():
    ensure_nltk_resources()


def test_ensure_nltk_resources_raises_when_missing(tmp_path):
    empty_dir = tmp_path / "empty_nltk_data"
    empty_dir.mkdir()

    code = f"""
        import nltk

        # Restrict NLTK to an empty directory so no installed corpora are found.
        nltk.data.path[:] = [{str(empty_dir)!r}]

        from src.features.text_preprocessing import (
            NLTKResourceError, ensure_nltk_resources,
        )

        try:
            ensure_nltk_resources()
        except NLTKResourceError as exc:
            print(exc)
        else:
            raise SystemExit("ensure_nltk_resources did not raise")
    """
    result = _run_python(code, cwd=tmp_path, env_extra={"NLTK_DATA": str(empty_dir)})

    assert result.returncode == 0, result.stderr
    message = result.stdout
    assert "Missing required NLTK resources" in message
    assert "stopwords" in message
    assert "wordnet" in message
    assert list(empty_dir.iterdir()) == [], "resources were downloaded"


def test_nltk_resource_error_is_runtime_error():
    assert issubclass(NLTKResourceError, RuntimeError)
    assert tp.REQUIRED_NLTK_RESOURCES == ("stopwords", "wordnet")
