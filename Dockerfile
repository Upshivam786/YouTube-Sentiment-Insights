FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy dependency definitions
COPY requirements-api.txt ./

# Install Python dependencies
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements-api.txt

# NLTK corpora required by src/features/text_preprocessing.py.
# Downloaded at build time only; the API never downloads at startup.
# Verify the English stopword list matches the one used to build the
# training data, and that WordNet is version 3.0.
ENV NLTK_DATA=/usr/local/share/nltk_data
RUN python -m nltk.downloader -q -e -d "$NLTK_DATA" stopwords wordnet \
    && python -W error::RuntimeWarning -c "import hashlib; from nltk.corpus import stopwords, wordnet; w = sorted(stopwords.words('english')); h = hashlib.sha256('\n'.join(w).encode()).hexdigest(); assert (len(w), h) == (198, '47608d511aa4fec95139d41e487109ab4a260313745d397210dbf966b1d3c225'), ('stopword drift', len(w), h); assert wordnet.get_version() == '3.0', wordnet.get_version()"

# Copy application source
COPY api/ ./api/
COPY src/ ./src/

# Fail the build if the API's own startup check or preprocessing would fail.
RUN python -W error::RuntimeWarning -c "from src.features.text_preprocessing import ensure_nltk_resources, preprocess_comment; ensure_nltk_resources(); assert preprocess_comment('The cats were running faster than the dogs') == 'cat running faster dog'"

# Expose API port
EXPOSE 8000

# Start FastAPI
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
