"""Shared text preprocessing for training-compatible inference.

``preprocess_comment`` reproduces, transformation for transformation, the
function of the same name in ``src/data/data_preprocessing.py`` that produced
the model's training data. Tests in ``tests/test_text_preprocessing.py`` lock
the two implementations together.

Unlike the training module, importing this module has no side effects: it does
not download NLTK data, create files, or register logging handlers. NLTK
corpora must be installed ahead of time (the API Docker image installs them at
build time); call ``ensure_nltk_resources()`` at startup to fail fast if they
are missing.
"""

import logging
import re
from functools import lru_cache

from nltk.corpus import stopwords, wordnet
from nltk.stem import WordNetLemmatizer

logger = logging.getLogger(__name__)

# Words removed from the stopword list because they carry sentiment.
RETAINED_WORDS = frozenset({"not", "but", "however", "no", "yet"})

# NLTK corpora required by preprocess_comment.
REQUIRED_NLTK_RESOURCES = ("stopwords", "wordnet")


class NLTKResourceError(RuntimeError):
    """Raised when NLTK corpora required for preprocessing are unavailable."""


@lru_cache(maxsize=1)
def get_stop_words() -> frozenset:
    """English stopwords minus sentiment-bearing words (cached)."""
    return frozenset(set(stopwords.words("english")) - RETAINED_WORDS)


@lru_cache(maxsize=1)
def get_lemmatizer() -> WordNetLemmatizer:
    """Shared WordNetLemmatizer instance (cached)."""
    return WordNetLemmatizer()


def ensure_nltk_resources() -> None:
    """Verify the NLTK corpora needed by ``preprocess_comment`` can be loaded.

    Resources are checked by loading them through the same corpus readers that
    preprocessing uses, so zipped corpora (e.g. ``wordnet.zip``) are handled the
    same way as at prediction time. Nothing is downloaded.

    Raises:
        NLTKResourceError: if any required corpus is missing.
    """
    # Lambdas defer attribute access: touching any attribute of NLTK's lazy
    # corpus loaders triggers loading, which must happen inside the try below.
    checks = {
        "stopwords": lambda: stopwords.words("english"),
        "wordnet": lambda: wordnet.ensure_loaded(),
    }

    missing = []
    for name in REQUIRED_NLTK_RESOURCES:
        try:
            checks[name]()
        except LookupError:
            missing.append(name)

    if missing:
        import nltk

        raise NLTKResourceError(
            "Missing required NLTK resources: "
            + ", ".join(missing)
            + ". Install them ahead of time, e.g. "
            "`python -m nltk.downloader -d \"$NLTK_DATA\" "
            + " ".join(missing)
            + "`. Searched: "
            + ", ".join(nltk.data.path)
        )


def preprocess_comment(comment):
    """Apply preprocessing transformations to a comment.

    Transformation logic and order are identical to
    ``src.data.data_preprocessing.preprocess_comment``; only the stopword set
    and lemmatizer construction are cached.
    """
    try:
        # Convert to lowercase
        comment = comment.lower()

        # Remove trailing and leading whitespaces
        comment = comment.strip()

        # Remove newline characters
        comment = re.sub(r'\n', ' ', comment)

        # Remove non-alphanumeric characters, except punctuation
        comment = re.sub(r'[^A-Za-z0-9\s!?.,]', '', comment)

        # Remove stopwords but retain important ones for sentiment analysis
        stop_words = get_stop_words()
        comment = ' '.join([word for word in comment.split() if word not in stop_words])

        # Lemmatize the words
        lemmatizer = get_lemmatizer()
        comment = ' '.join([lemmatizer.lemmatize(word) for word in comment.split()])

        return comment
    except Exception as e:
        logger.error(f"Error in preprocessing comment: {e}")
        return comment
