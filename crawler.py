import time
import requests
import xml.etree.ElementTree as ET
import logging
from datetime import datetime, timedelta
from typing import List, Optional, Callable
from functools import wraps
from urllib.parse import urlencode

from models import Paper

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def with_backoff(max_retries: int = 3, backoff_factor: float = 1.5):
    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs):
            retries = 0
            while retries < max_retries:
                try:
                    return func(*args, **kwargs)
                except requests.exceptions.RequestException as e:
                    logging.warning(f"Request failed: {e}. Retrying in {backoff_factor ** retries} seconds...")
                    time.sleep(backoff_factor ** retries)
                    retries += 1
            raise Exception(f"Max retries ({max_retries}) exceeded for {func.__name__}")
        return wrapper
    return decorator

class RateLimiter:
    def __init__(self, calls_per_second: float):
        self.interval = 1.0 / calls_per_second
        self.last_call_time = 0

    def __call__(self, func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            elapsed = time.time() - self.last_call_time
            if elapsed < self.interval:
                time.sleep(self.interval - elapsed)
            self.last_call_time = time.time()
            return func(*args, **kwargs)
        return wrapper
class PubMedClient:
    BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    # PubMed allows 3 requests per second
    _rate_limit = RateLimiter(3)

    @with_backoff()
    @_rate_limit
    def _esearch(self, term: str, retmax: int = 1000) -> List[str]:
        params = {
            "db": "pubmed",
            "term": term,
            "retmax": retmax,
            "field": "title/abstract",
            "retmode": "json",
        }
        response = requests.get(f"{self.BASE_URL}esearch.fcgi", params=params)
        response.raise_for_status()
        data = response.json()
        return data["esearchresult"]["idlist"]

    @with_backoff()
    @_rate_limit
    def _efetch(self, ids: List[str]) -> str:
        # Use POST to avoid URI too long errors with many IDs
        data = {
            "db": "pubmed",
            "id": ",".join(ids),
            "retmode": "xml",
        }
        response = requests.post(f"{self.BASE_URL}efetch.fcgi", data=data)
        response.raise_for_status()
        return response.text

    def fetch_papers(self, term: str, days: int = 30) -> List[Paper]:
        today = datetime.now()
        since_date = today - timedelta(days=days)
        
        # Adding date range to the search term
        since_str = since_date.strftime('%Y/%m/%d')
        today_str = today.strftime('%Y/%m/%d')
        term_with_date = f'{term} AND (("{since_str}"[Date - Publication] : "{today_str}"[Date - Publication]))'

        logging.info(f"Searching PubMed for term: '{term_with_date}'")
        id_list = self._esearch(term_with_date)
        if not id_list:
            logging.info("No papers found in PubMed for the given term and date range.")
            return []

        logging.info(f"Found {len(id_list)} PubMed IDs. Fetching details...")
        # Batch into chunks of 100 to avoid URI too long errors
        papers = []
        chunk_size = 100
        for i in range(0, len(id_list), chunk_size):
            chunk = id_list[i:i + chunk_size]
            xml_data = self._efetch(chunk)
            papers.extend(self._parse_pubmed_xml(xml_data))
        return papers

    def _parse_pubmed_xml(self, xml_data: str) -> List[Paper]:
        papers = []
        root = ET.fromstring(xml_data)
        for article in root.findall(".//PubmedArticle"):
            try:
                pmid = article.findtext(".//PMID")
                title = article.findtext(".//ArticleTitle")
                abstract_elem = article.find(".//AbstractText")
                abstract = "".join(abstract_elem.itertext()) if abstract_elem is not None else "No abstract available."

                authors = [
                    f"{author.findtext('LastName', default='')} {author.findtext('Initials', default='')}".strip()
                    for author in article.findall(".//AuthorList/Author")
                ]

                journal_title = article.findtext(".//Journal/Title", default="Unknown Journal")

                pub_date_elem = article.find(".//ArticleDate") or article.find(".//JournalIssue/PubDate")
                published_date = None
                if pub_date_elem:
                    year = pub_date_elem.findtext("Year")
                    month = pub_date_elem.findtext("Month")
                    day = pub_date_elem.findtext("Day")
                    if year:
                        # Attempt to parse as full date, otherwise just year
                        try:
                            if month and day:
                                published_date = datetime.strptime(f"{year}-{month}-{day}", "%Y-%b-%d")
                            elif month:
                                published_date = datetime.strptime(f"{year}-{month}", "%Y-%b")
                            else:
                                published_date = datetime.strptime(year, "%Y")
                        except ValueError:
                            try:
                                # Try parsing month as integer if not abbreviated name
                                if month and day:
                                    published_date = datetime.strptime(f"{year}-{int(month):02d}-{day}", "%Y-%m-%d")
                                elif month:
                                    published_date = datetime.strptime(f"{year}-{int(month):02d}", "%Y-%m")
                                else:
                                    published_date = datetime.strptime(year, "%Y")
                            except ValueError:
                                published_date = datetime.now() # Fallback

                if not published_date:
                    published_date = datetime.now() # Default to now if no date found

                doi_elem = article.find(".//ELocationID[@EIdType='doi']")
                doi = doi_elem.text if doi_elem is not None else None

                keywords = [
                    kw.text for kw in article.findall(".//KeywordList/Keyword") if kw.text
                ]

                # Construct URL. PubMed Central (PMC) usually has the full text.
                # If DOI is present, a general resolver link is also good.
                if doi:
                    url = f"https://doi.org/{doi}"
                elif pmid:
                    url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                else:
                    url = "No URL available."

                paper = Paper(
                    id=f"pubmed-{pmid}",
                    title=title or "No Title",
                    authors=authors,
                    abstract=abstract,
                    source="PubMed",
                    url=url,
                    published_date=published_date,
                    keywords=keywords,
                    doi=doi,
                )
                papers.append(paper)
            except Exception as e:
                logging.error(f"Error parsing PubMed article: {e}. Skipping article.")
                continue
        return papers

class OpenAlexClient:
    """Fetch preprints from bioRxiv/medRxiv via OpenAlex API.
    
    OpenAlex is an open scholarly meta-database that indexes bioRxiv and medRxiv
    papers with rich metadata including abstracts, DOIs, and authors.
    Rate limit: 10 req/s (no API key needed for basic usage).
    """
    BASE_URL = "https://api.openalex.org/works"
    
    # OpenAlex source IDs
    SOURCES = {
        "biorxiv": "S4306402567",   # bioRxiv (Cold Spring Harbor Laboratory)
        "medrxiv": "S3005729997",   # medRxiv
    }
    
    def __init__(self, config: dict = None):
        self._rate_limit = 1 / 10  # 10 req/s, one at a time
        self.last_request = 0.0

    def _throttle(self):
        elapsed = time.time() - self.last_request
        if elapsed < self._rate_limit:
            time.sleep(self._rate_limit - elapsed)
        self.last_request = time.time()

    @with_backoff(max_retries=3, backoff_factor=1.5)
    def _get(self, params: dict) -> dict:
        self._throttle()
        headers = {"User-Agent": "NeuroscienceCrawler/1.0 (mailto:example@example.com)"}
        response = requests.get(self.BASE_URL, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        return response.json()

    def fetch_papers(
        self,
        keywords: List[str],
        days: int = 30,
        source: str = "biorxiv",
    ) -> List[Paper]:
        """Fetch papers from OpenAlex filtered by keyword and date."""
        source_id = self.SOURCES.get(source)
        if not source_id:
            logging.warning(f"Unknown source '{source}'. Skipping.")
            return []

        today = datetime.now()
        since_date = today - timedelta(days=days)
        
        # Search across all keywords in title_and_abstract
        # OpenAlex uses spaces as OR, so we search for the broadest term
        query = " ".join(keywords)
        
        params = {
            "filter": f"primary_location.source.id:{source_id},from_publication_date:{since_date.strftime('%Y-%m-%d')}",
            "sort": "publication_date:desc",
            "per_page": 200,
            "select": "id,doi,title,authorships,publication_date,abstract_inverted_index,primary_location,keywords",
        }
        
        logging.info(f"Fetching {source} papers via OpenAlex (keywords: {keywords[:3]}...)")
        
        all_papers = []
        page = 1
        
        while True:
            params["page"] = page
            try:
                data = self._get(params)
            except Exception as e:
                logging.error(f"OpenAlex request failed: {e}")
                break

            results = data.get("results", [])
            if not results:
                break

            for work in results:
                try:
                    paper = self._parse_work(work, source)
                    if paper:
                        all_papers.append(paper)
                except Exception as e:
                    logging.debug(f"Skipping work parse error: {e}")
                    continue

            meta = data.get("meta", {})
            if page >= meta.get("count", 0) // meta.get("per_page", 200) + 1:
                break
            if len(results) < meta.get("per_page", 200):
                break
            page += 1

        logging.info(f"Found {len(all_papers)} papers from {source} via OpenAlex")
        return all_papers

    def _parse_work(self, work: dict, source: str) -> Optional[Paper]:
        """Parse an OpenAlex Work into a Paper dataclass."""
        title = work.get("title", "")
        if not title:
            return None

        doi_raw = work.get("doi", "")
        doi = doi_raw.replace("https://doi.org/", "") if doi_raw else None
        
        work_id = work.get("id", "")
        paper_id = f"{source}-{doi}" if doi else f"{source}-{work_id.split('/')[-1]}"

        # Parse authors
        authors = []
        for auth in work.get("authorships", []):
            name = auth.get("author", {}).get("display_name", "")
            if name:
                authors.append(name)

        # Parse abstract from inverted index
        abstract = self._decode_abstract(work.get("abstract_inverted_index"))

        # Parse date
        pub_date_str = work.get("publication_date", "")
        published_date = datetime.now()
        if pub_date_str:
            try:
                published_date = datetime.strptime(pub_date_str, "%Y-%m-%d")
            except ValueError:
                try:
                    published_date = datetime.strptime(pub_date_str, "%Y-%m")
                except ValueError:
                    pass

        # Keywords from OpenAlex
        keywords = []
        for kw in work.get("keywords", []):
            kw_name = kw.get("display_name", "")
            if kw_name:
                keywords.append(kw_name.lower())

        # URL
        if doi:
            url = f"https://doi.org/{doi}"
        else:
            url = f"https://www.{source}.org/"

        return Paper(
            id=paper_id,
            title=title,
            authors=authors,
            abstract=abstract,
            source=source,
            url=url,
            published_date=published_date,
            keywords=keywords,
            doi=doi,
        )

    @staticmethod
    def _decode_abstract(inverted_index: Optional[dict]) -> str:
        """Decode OpenAlex's inverted-index abstract format to plain text."""
        if not inverted_index:
            return "No abstract available."
        # Build a list of (position, word) pairs
        word_positions = []
        for word, positions in inverted_index.items():
            for pos in positions:
                word_positions.append((pos, word))
        word_positions.sort(key=lambda x: x[0])
        return " ".join(word for _, word in word_positions)


def matches_keywords(paper: Paper, keywords: List[str]) -> bool:
    if not keywords:
        return True
    
    text_to_search = (paper.title + " " + paper.abstract + " " + " ".join(paper.keywords) + " " + " ".join(paper.authors)).lower()
    return any(keyword.lower() in text_to_search for keyword in keywords)

def deduplicate(papers: List[Paper]) -> List[Paper]:
    seen = set()
    deduplicated_papers = []
    for paper in papers:
        unique_id = paper.doi if paper.doi else paper.title # Prefer DOI for uniqueness
        if unique_id and unique_id.lower() not in seen:
            seen.add(unique_id.lower())
            deduplicated_papers.append(paper)
        elif not unique_id: # If no DOI or title, treat as unique for now (less ideal)
            deduplicated_papers.append(paper)
        else:
            logging.debug(f"Skipping duplicate paper: {paper.title} (DOI: {paper.doi})")
    return deduplicated_papers

class Crawler:
    def __init__(self):
        self.pubmed_client = PubMedClient()
        self.papers_cache: List[Paper] = []

    def crawl(self, keywords: List[str], days: int = 30) -> List[Paper]:
        logging.info(f"Starting crawl with keywords: {keywords}, days: {days}")
        
        # PubMed
        pubmed_papers = self.pubmed_client.fetch_papers(term=" ".join(keywords), days=days)
        logging.info(f"Fetched {len(pubmed_papers)} from PubMed.")

        # OpenAlex (replaces deprecated bioRxiv API)
        openalex = OpenAlexClient()
        biorxiv_papers = openalex.fetch_papers(keywords=keywords, days=days, source="biorxiv")
        medrxiv_papers = openalex.fetch_papers(keywords=keywords, days=days, source="medrxiv")
        logging.info(f"Fetched {len(biorxiv_papers)} from bioRxiv + {len(medrxiv_papers)} from medRxiv via OpenAlex.")

        all_new_papers = pubmed_papers + biorxiv_papers + medrxiv_papers

        filtered_papers = [paper for paper in all_new_papers if matches_keywords(paper, keywords)]
        logging.info(f"Filtered to {len(filtered_papers)} papers matching keywords.")
        
        deduplicated_papers = deduplicate(filtered_papers)
        logging.info(f"Deduplicated to {len(deduplicated_papers)} unique papers.")

        self.papers_cache = sorted(deduplicated_papers, key=lambda p: p.published_date, reverse=True)
        return self.papers_cache

def output_csv(papers: List[Paper], filename: str):
    import csv
    if not papers:
        logging.info("No papers to write to CSV.")
        return

    with open(filename, 'w', newline='', encoding='utf-8') as f:
        fieldnames = ["id", "title", "authors", "abstract", "source", "url", "published_date", "keywords", "doi"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for paper in papers:
            row = paper.to_dict()
            row["authors"] = "; ".join(row["authors"])
            row["keywords"] = "; ".join(row["keywords"])
            writer.writerow(row)
    logging.info(f"Successfully wrote {len(papers)} papers to {filename}")

def output_md(papers: List[Paper], filename: str):
    if not papers:
        logging.info("No papers to write to Markdown.")
        return

    with open(filename, 'w', encoding='utf-8') as f:
        f.write("# Neuroscience Research Papers\n\n")
        for paper in papers:
            f.write(f"## {paper.title}\n")
            f.write(f"**Authors:** {', '.join(paper.authors)}\n")
            f.write(f"**Source:** {paper.source}\n")
            f.write(f"**Published Date:** {paper.published_date.strftime('%Y-%m-%d')}\n")
            if paper.doi:
                f.write(f"**DOI:** [{paper.doi}](https://doi.org/{paper.doi})\n")
            f.write(f"**URL:** <{paper.url}>\n")
            if paper.keywords:
                f.write(f"**Keywords:** {', '.join(paper.keywords)}\n")
            f.write(f"\n{paper.abstract}\n\n---\n\n")
    logging.info(f"Successfully wrote {len(papers)} papers to {filename}")

