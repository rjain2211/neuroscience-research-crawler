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
        params = {
            "db": "pubmed",
            "id": ",".join(ids),
            "retmode": "xml",
        }
        response = requests.get(f"{self.BASE_URL}efetch.fcgi", params=params)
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
        xml_data = self._efetch(id_list)
        return self._parse_pubmed_xml(xml_data)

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

class BioRxivClient:
    BASE_URL = "https://api.biorxiv.org/details/"
    # BioRxiv API limits to 1 request per second typically, but let's be safe.
    _rate_limit = RateLimiter(1) 

    @with_backoff()
    @_rate_limit
    def fetch_papers(self, subject: str = "neuroscience", days: int = 30) -> List[Paper]:
        # BioRxiv API for details doesn't directly support date filtering, 
        # so we'll fetch and then filter.
        # Max results per page for biorxiv is 100. We might need multiple calls.
        
        logging.info(f"Fetching BioRxiv papers for subject: '{subject}'")
        
        all_papers = []
        offset = 0
        limit = 100 # Max per request
        
        while True:
            url = f"{self.BASE_URL}{subject}/{offset}/{limit}"
            try:
                response = requests.get(url)
                response.raise_for_status()
                data = response.json()
            except requests.exceptions.RequestException as e:
                logging.error(f"Error fetching BioRxiv data from {url}: {e}")
                break # Exit on error
            
            if not data.get('collection'):
                break # No more papers
            
            for item in data['collection']:
                try:
                    published_date = datetime.strptime(item['date'], '%Y-%m-%d')
                    if (datetime.now() - published_date).days <= days:
                        authors_full = item.get('authors', '').split(';')
                        authors_formatted = [a.strip() for a in authors_full if a.strip()]

                        paper = Paper(
                            id=f"biorxiv-{item['doi']}" if item.get('doi') else f"biorxiv-{item['id']}",
                            title=item.get('title', 'No Title'),
                            authors=authors_formatted,
                            abstract=item.get('abstract', 'No abstract available.'),
                            source="bioRxiv",
                            url=item.get('link', f"https://www.biorxiv.org/content/10.1101/{item['doi']}" if item.get('doi') else "No URL available."),
                            published_date=published_date,
                            keywords=[], # BioRxiv API doesn't readily provide keywords in this endpoint
                            doi=item.get('doi'),
                        )
                        all_papers.append(paper)
                except KeyError as e:
                    logging.warning(f"Missing key in BioRxiv item: {e}. Skipping item.")
                except ValueError as e:
                    logging.warning(f"Date parsing error for BioRxiv item: {e}. Skipping item.")
            
            if len(data['collection']) < limit: # Reached end of results for this subject
                break
            
            offset += limit
            # To avoid hitting rate limits, especially for subjects with many papers
            time.sleep(self._rate_limit.interval) 

        logging.info(f"Found {len(all_papers)} bioRxiv papers for '{subject}' within {days} days.")
        return all_papers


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
        self.biorxiv_client = BioRxivClient()
        self.papers_cache: List[Paper] = []

    def crawl(self, keywords: List[str], days: int) -> List[Paper]:
        logging.info(f"Starting crawl with keywords: {keywords}, days: {days}")
        pubmed_papers = self.pubmed_client.fetch_papers(term=" ".join(keywords), days=days)
        biorxiv_papers = self.biorxiv_client.fetch_papers(subject="neuroscience", days=days) # BioRxiv is more subject-based

        all_new_papers = pubmed_papers + biorxiv_papers
        logging.info(f"Fetched {len(pubmed_papers)} from PubMed and {len(biorxiv_papers)} from BioRxiv.")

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

