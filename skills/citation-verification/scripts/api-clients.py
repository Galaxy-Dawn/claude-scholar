#!/usr/bin/env python3
"""
API Clients for Citation Verification

提供三个主要 API 客户端:
1. CrossRefClient - DOI 验证
2. ArXivClient - arXiv 论文验证
3. SemanticScholarClient - 通用学术搜索

每个客户端都包含:
- 错误处理
- 重试机制
- 速率限制
- 结果标准化
"""

import re
import time
from abc import ABC, abstractmethod
from itertools import islice
from typing import Dict, Iterator, Optional
from urllib.parse import urlsplit

import requests


_ARXIV_ID = r'([0-9]{4}\.[0-9]{4,5}|[a-z][a-z-]*/[0-9]{7})(v[1-9][0-9]*)?'
_ARXIV_DOI = r'(?i:10\.48550/arxiv\.)'


def _same_doi(requested, actual):
    return isinstance(actual, str) and actual.strip().casefold() == requested.strip().casefold()


def _arxiv_doi_id(doi):
    match = re.fullmatch(_ARXIV_DOI + f'({_ARXIV_ID})', doi.strip()) if doi else None
    return match[1] if match else ''


def _merge_arxiv_ids(*ids):
    """同一论文保留明确版本。空串表示未指定，None 表示无效或冲突。"""
    base = version = ''
    for value in ids:
        if value is None or value == '':
            continue
        match = re.fullmatch(_ARXIV_ID, value) if isinstance(value, str) else None
        if not match or (base and base != match[1]):
            return None
        if version and match[2] and version != match[2]:
            return None
        base, version = match[1], version or match[2] or ''
    return base + version


def _matches_arxiv_id(requested, actual):
    """返回值须包含请求指定的版本，未指定时才接受任意版本。"""
    return actual is not None and _merge_arxiv_ids(requested, actual) == actual


def _note_ids(text, allow_bare=True):
    if not isinstance(text, str):
        return []
    # 英文标识符边界允许版本号紧邻中文。
    prefix = r'(?ai:\barxiv(?:\s*[:：]\s*|\.org/(?:abs|pdf|html)/))'
    identifier = rf'({_ARXIV_ID})(?![A-Za-z0-9_])'
    # 先单独识别预印本 DOI，避免在其他 DOI 的后缀中匹配编号。
    doi_pattern = r'(?a:\b)' + _ARXIV_DOI + identifier + r'(?![./-][A-Za-z0-9])'
    ids = [m[1] for m in re.finditer(doi_pattern, text)]
    text = re.sub(r'(?a:\b)10\.[0-9]{4,9}/[^\s,;，；。]+', ' ', text)
    ids.extend(m[1] for m in re.finditer(prefix + identifier, text))
    if ids:
        return ids
    match = (re.search(r'(?<![\w./-])' + identifier, text) if allow_bare
             else re.fullmatch(identifier, text.strip()))
    return [match[1]] if match else []


class RateLimiter:
    """速率限制器"""

    def __init__(self, calls_per_minute: int):
        self.calls_per_minute = calls_per_minute
        self.last_call = 0
        self.min_interval = 60.0 / calls_per_minute

    def wait_if_needed(self):
        """如果需要,等待以满足速率限制"""
        elapsed = time.time() - self.last_call
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self.last_call = time.time()


class APIClient(ABC):
    """API 客户端基类"""

    def __init__(self, rate_limit: int = 20):
        """
        Args:
            rate_limit: 每分钟最大请求数
        """
        self.rate_limiter = RateLimiter(rate_limit)

    @abstractmethod
    def search(self, **kwargs) -> Optional[Dict]:
        """搜索论文"""
        pass

    def _retry_request(self, func, max_retries: int = 3):
        """带重试的请求"""
        for i in range(max_retries):
            try:
                self.rate_limiter.wait_if_needed()
                return func()
            except requests.exceptions.RequestException as e:
                if i == max_retries - 1:
                    raise
                time.sleep(2 ** i)  # 指数退避
        return None


class CrossRefClient(APIClient):
    """CrossRef API 客户端

    用于通过 DOI 验证论文信息

    API 文档: https://api.crossref.org/
    """

    def __init__(self, rate_limit: int = 50):
        """
        Args:
            rate_limit: 每分钟最大请求数 (CrossRef 限制较宽松)
        """
        super().__init__(rate_limit)
        self.base_url = "https://api.crossref.org"

    def search_by_doi(self, doi: str) -> Optional[Dict]:
        """通过 DOI 搜索论文

        Args:
            doi: DOI 标识符 (如 10.1038/nature12345)

        Returns:
            标准化的论文信息字典,如果未找到则返回 None
        """
        def request():
            url = f"{self.base_url}/works/{doi}"
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            return response.json()

        try:
            data = self._retry_request(request)
            if data and 'message' in data:
                work = data['message']
                if _same_doi(doi, work.get('DOI')):
                    return self._normalize_result(work)
            return None
        except Exception as e:
            print(f"CrossRef API 错误: {e}")
            return None

    def search(self, doi: str = None, **kwargs) -> Optional[Dict]:
        """搜索论文 (统一接口)"""
        if doi:
            return self.search_by_doi(doi)
        return None

    def _normalize_result(self, data: Dict) -> Dict:
        """标准化 CrossRef 返回结果"""
        # 提取标题
        title = data.get('title', [''])[0] if 'title' in data else ''

        # 提取作者
        authors = []
        if 'author' in data:
            for author in data['author']:
                given = author.get('given', '')
                family = author.get('family', '')
                if given and family:
                    authors.append(f"{given} {family}")
                elif family:
                    authors.append(family)

        # 提取年份
        year = None
        if 'published' in data:
            date_parts = data['published'].get('date-parts', [[]])[0]
            if date_parts:
                year = date_parts[0]
        elif 'created' in data:
            date_parts = data['created'].get('date-parts', [[]])[0]
            if date_parts:
                year = date_parts[0]

        # 提取期刊/会议名称
        venue = ''
        if 'container-title' in data:
            venue = data['container-title'][0] if data['container-title'] else ''

        return {
            'title': title,
            'authors': authors,
            'year': year,
            'venue': venue,
            'doi': data.get('DOI', ''),
            'type': data.get('type', ''),
            'source': 'crossref'
        }

    def get_bibtex(self, doi: str) -> Optional[str]:
        """通过 DOI 获取 BibTeX

        Args:
            doi: DOI 标识符

        Returns:
            BibTeX 字符串,如果失败则返回 None
        """
        def request():
            url = f"https://doi.org/{doi}"
            headers = {"Accept": "application/x-bibtex"}
            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()
            return response.text

        try:
            return self._retry_request(request)
        except Exception as e:
            print(f"获取 BibTeX 失败: {e}")
            return None


class ArXivClient(APIClient):
    """arXiv API 客户端

    用于验证 arXiv 预印本论文

    API 文档: https://info.arxiv.org/help/api/
    """

    def __init__(self, rate_limit: int = 20):
        """
        Args:
            rate_limit: 每分钟最大请求数
        """
        super().__init__(rate_limit)
        try:
            import arxiv
            self.arxiv = arxiv
        except ImportError:
            raise ImportError("需要安装 arxiv 库: pip install arxiv")

    def search_by_id(self, arxiv_id: str) -> Optional[Dict]:
        """通过 arXiv ID 搜索论文

        Args:
            arxiv_id: arXiv 标识符 (如 2301.12345 或 cs/0703001)

        Returns:
            标准化的论文信息字典,如果未找到则返回 None
        """
        def request():
            search = self.arxiv.Search(id_list=[arxiv_id])
            paper = next(search.results())
            return paper

        try:
            self.rate_limiter.wait_if_needed()
            data = self._normalize_result(request())
            return data if _matches_arxiv_id(arxiv_id, data['arxiv_id']) else None
        except StopIteration:
            print(f"arXiv 论文未找到: {arxiv_id}")
            return None
        except Exception as e:
            print(f"arXiv API 错误: {e}")
            return None

    def search_by_title(self, title: str, max_results: int = 5) -> Optional[Dict]:
        """通过标题搜索论文

        Args:
            title: 论文标题
            max_results: 最大返回结果数

        Returns:
            标准化的论文信息字典(第一个结果),如果未找到则返回 None
        """
        def request():
            search = self.arxiv.Search(
                query=f'ti:"{title}"',
                max_results=max_results,
                sort_by=self.arxiv.SortCriterion.Relevance
            )
            results = list(search.results())
            return results[0] if results else None

        try:
            self.rate_limiter.wait_if_needed()
            paper = request()
            if paper:
                return self._normalize_result(paper)
            return None
        except Exception as e:
            print(f"arXiv API 错误: {e}")
            return None

    def search(self, arxiv_id: str = None, title: str = None, **kwargs) -> Optional[Dict]:
        """搜索论文 (统一接口)"""
        if arxiv_id:
            return self.search_by_id(arxiv_id)
        elif title:
            return self.search_by_title(title)
        return None

    def _normalize_result(self, paper) -> Dict:
        """标准化 arXiv 返回结果"""
        # 提取 arXiv ID
        arxiv_id = urlsplit(paper.entry_id).path.removeprefix('/abs/')

        return {
            'title': paper.title,
            'authors': [a.name for a in paper.authors],
            'year': paper.published.year,
            'venue': 'arXiv',
            'arxiv_id': arxiv_id,
            'doi': paper.doi if hasattr(paper, 'doi') else None,
            'abstract': paper.summary,
            'pdf_url': paper.pdf_url,
            'source': 'arxiv'
        }

    @staticmethod
    def extract_arxiv_id(text: str) -> Optional[str]:
        """从文本中提取 arXiv ID

        Args:
            text: 包含 arXiv ID 的文本

        Returns:
            arXiv ID,如果未找到则返回 None
        """
        return _merge_arxiv_ids(*_note_ids(text)) or None


class SemanticScholarClient(APIClient):
    """Semantic Scholar API 客户端

    用于通用学术论文搜索和验证

    API 文档: https://api.semanticscholar.org/api-docs/
    """

    def __init__(self, rate_limit: int = 20):
        """
        Args:
            rate_limit: 每分钟最大请求数 (Semantic Scholar 限制: 100 requests/5min)
        """
        super().__init__(rate_limit)
        try:
            from semanticscholar import SemanticScholar
            self.sch = SemanticScholar()
        except ImportError:
            raise ImportError("需要安装 semanticscholar 库: pip install semanticscholar")

    def search_by_title(self, title: str, max_results: int = 5) -> Optional[Dict]:
        """通过标题搜索论文

        Args:
            title: 论文标题
            max_results: 最大返回结果数

        Returns:
            标准化的论文信息字典(第一个结果),如果未找到则返回 None
        """
        return next(self._title_candidates(title, max_results), None)

    def _title_candidates(self, title: str, max_results: int = 5) -> Iterator[Dict]:
        """按相关度返回候选论文，限制分页迭代器读取的结果数。"""
        try:
            self.rate_limiter.wait_if_needed()
            results = self.sch.search_paper(title, limit=max_results)
            for paper in islice(results, max_results):
                try:
                    data = self._normalize_result(paper)
                except (AttributeError, TypeError, KeyError, ValueError):
                    continue
                if isinstance(data['title'], str) and data['title'].strip():
                    yield data
        except Exception as e:
            print(f"Semantic Scholar API 错误: {e}")

    def search_by_doi(self, doi: str) -> Optional[Dict]:
        """通过 DOI 搜索论文

        Args:
            doi: DOI 标识符

        Returns:
            标准化的论文信息字典,如果未找到则返回 None
        """
        try:
            self.rate_limiter.wait_if_needed()
            paper = self.sch.get_paper(f"DOI:{doi}")
            if paper:
                return self._normalize_result(paper)
            return None
        except Exception as e:
            print(f"Semantic Scholar API 错误: {e}")
            return None

    def search(self, title: str = None, doi: str = None, **kwargs) -> Optional[Dict]:
        """搜索论文 (统一接口)"""
        if doi:
            return self.search_by_doi(doi)
        elif title:
            return self.search_by_title(title)
        return None

    def _normalize_result(self, paper) -> Dict:
        """标准化 Semantic Scholar 返回结果"""
        external_ids = getattr(paper, 'externalIds', None) or {}
        return {
            'title': paper.title,
            'authors': [a.name for a in getattr(paper, 'authors', None) or []],
            'year': getattr(paper, 'year', None),
            'venue': getattr(paper, 'venue', ''),
            'paperId': getattr(paper, 'paperId', None),
            'doi': external_ids.get('DOI'),
            'arxiv_id': external_ids.get('ArXiv'),
            'citationCount': getattr(paper, 'citationCount', 0),
            'abstract': getattr(paper, 'abstract', ''),
            'source': 'semantic_scholar'
        }


class CitationAPIManager:
    """统一的 API 管理器

    协调三个 API 客户端,实现智能的 API 选择策略
    """

    def __init__(self):
        """初始化所有 API 客户端"""
        self.crossref = None
        self.arxiv = None
        self.semantic_scholar = None

        # 尝试初始化各个客户端
        try:
            self.crossref = CrossRefClient()
        except Exception as e:
            print(f"警告: CrossRef 客户端初始化失败: {e}")

        try:
            self.arxiv = ArXivClient()
        except Exception as e:
            print(f"警告: arXiv 客户端初始化失败: {e}")

        try:
            self.semantic_scholar = SemanticScholarClient()
        except Exception as e:
            print(f"警告: Semantic Scholar 客户端初始化失败: {e}")

    def verify_citation(self, citation_info: Dict) -> tuple[bool, Optional[str], Optional[Dict]]:
        """验证引用

        实现 API 选择策略:
        1. DOI 优先 → CrossRef，预印本 DOI 与指定的 arXiv 编号或版本冲突时拒绝
        2. arXiv ID → arXiv，回退时仍需匹配普通 DOI
        3. 标题搜索 → Semantic Scholar，核对标题（忽略大小写和空白差异）及已有标识符

        Args:
            citation_info: 引用信息字典,可能包含 doi, arxiv_id, title, authors 等字段

        Returns:
            (exists, api_source, api_data)
            - exists: 论文是否存在
            - api_source: 验证来源 ('crossref', 'arxiv', 'semantic_scholar')
            - api_data: API 返回的标准化数据
        """
        doi = citation_info.get('doi')
        explicit = citation_info.get('arxiv_id')
        if any(v is not None and not isinstance(v, str) for v in (doi, explicit)):
            return False, None, None
        doi, explicit = (doi or '').strip(), (explicit or '').strip()
        doi_id = _arxiv_doi_id(doi)
        note_ids = _note_ids(citation_info.get('note'), allow_bare=not (explicit or doi_id))
        arxiv_id = _merge_arxiv_ids(explicit, doi_id, *note_ids)
        if arxiv_id is None:
            return False, None, None

        # 不带版本的预印本 DOI 不能证明指定版本存在。
        if doi and self.crossref and (not doi_id or doi_id == arxiv_id):
            data = self.crossref.search_by_doi(doi)
            if data:
                return True, 'crossref', data

        def matches_ids(data):
            actual = data.get('doi')
            if actual is not None and not isinstance(actual, str):
                return False
            if doi and not doi_id and not _same_doi(doi, actual):
                return False
            # 预印本可以另有期刊 DOI，按 arXiv 编号及版本核对。
            result = _merge_arxiv_ids(data.get('arxiv_id'), _arxiv_doi_id(actual))
            return _matches_arxiv_id(arxiv_id, result)

        if arxiv_id and self.arxiv:
            data = self.arxiv.search_by_id(arxiv_id)
            if data and matches_ids(data):
                return True, 'arxiv', data

        title = citation_info.get('title')
        if isinstance(title, str) and title.strip() and self.semantic_scholar:
            expected = title.casefold().split()
            for data in self.semantic_scholar._title_candidates(title.strip()):
                if data['title'].casefold().split() == expected and matches_ids(data):
                    return True, 'semantic_scholar', data

        return False, None, None

    def get_bibtex(self, doi: str) -> Optional[str]:
        """通过 DOI 获取 BibTeX

        Args:
            doi: DOI 标识符

        Returns:
            BibTeX 字符串,如果失败则返回 None
        """
        if self.crossref:
            return self.crossref.get_bibtex(doi)
        return None


# ============================================================================
# 使用示例
# ============================================================================

if __name__ == '__main__':
    # 示例 1: 使用 CrossRef 客户端
    print("示例 1: CrossRef 客户端")
    print("-" * 60)
    crossref = CrossRefClient()
    result = crossref.search_by_doi("10.48550/arXiv.1706.03762")
    if result:
        print(f"标题: {result['title']}")
        print(f"作者: {', '.join(result['authors'][:3])}")
        print(f"年份: {result['year']}")
    print()

    # 示例 2: 使用 arXiv 客户端
    print("示例 2: arXiv 客户端")
    print("-" * 60)
    try:
        arxiv_client = ArXivClient()
        result = arxiv_client.search_by_id("1706.03762")
        if result:
            print(f"标题: {result['title']}")
            print(f"作者: {', '.join(result['authors'][:3])}")
            print(f"年份: {result['year']}")
    except ImportError as e:
        print(f"跳过: {e}")
    print()

    # 示例 3: 使用 Semantic Scholar 客户端
    print("示例 3: Semantic Scholar 客户端")
    print("-" * 60)
    try:
        ss_client = SemanticScholarClient()
        result = ss_client.search_by_title("Attention is All You Need")
        if result:
            print(f"标题: {result['title']}")
            print(f"作者: {', '.join(result['authors'][:3])}")
            print(f"年份: {result['year']}")
            print(f"引用数: {result['citationCount']}")
    except ImportError as e:
        print(f"跳过: {e}")
    print()

    # 示例 4: 使用统一管理器
    print("示例 4: 统一 API 管理器")
    print("-" * 60)
    manager = CitationAPIManager()
    citation_info = {
        'title': 'Attention is All You Need',
        'authors': ['Vaswani', 'Shazeer'],
        'year': '2017'
    }
    exists, source, data = manager.verify_citation(citation_info)
    if exists:
        print(f"验证成功!")
        print(f"来源: {source}")
        print(f"标题: {data['title']}")
        print(f"年份: {data['year']}")
