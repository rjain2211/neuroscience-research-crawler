# Neuroscience Research Crawler

Automated workflow to fetch, filter, and organize the latest neuroscience research papers from PubMed and bioRxiv/medRxiv.

## Features
- **PubMed API** — search and fetch new papers on configurable neuroscience topics
- **bioRxiv/medRxiv API** — fetch latest preprints by subject
- **Configurable keywords** — customize search terms, date ranges, and filters
- **Daily digests** — see new papers each day without duplicates
- **REST API** — serve results via Flask for easy consumption
- **Docker support** — run anywhere

## Setup

```bash
pip install -r requirements.txt
cp config.example.yaml config.yaml
# Edit config.yaml with your preferences
python crawler.py
```

## Usage

```bash
# Run a full crawl
python crawler.py

# Serve the API
python app.py

# Or with Docker
docker-compose up
```

## Configuration

Edit `config.yaml`:
- `sources`: enable/disable PubMed, bioRxiv, medRxiv
- `keywords`: list of neuroscience search terms
- `max_results`: papers per source
- `days_back`: how far to look back
- `output`: where to save results
