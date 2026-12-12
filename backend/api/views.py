import json
import logging
import zipfile

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from analysis import generic
from analysis.csharp import extract, resolve
from analysis.csharp.packages import expand_packages
from analysis.csharp.unknowns import stop_rule
from analysis.docs import LEVELS
from analysis.tree import FUNCTION_KINDS, TreeBuilder, program_functions, project_files
from analysis.explore import PathError, walk
from analysis.graph import build_graph, recursive
from api.cache import ANALYSES, MINUTE, PACKAGES
from api.docs import QUOTA, AllModelsBusy, GenerationNotRequested, OverBudget, document, read_file_for
from api.llm import LLMUnavailable
from api.sources import HttpSources
from api.utils import GitHubUnavailable, fetch_github_zipball, get_zipball_content, resolve_commit
from sourcehack2026.models import Analysis, Extraction, Resolution

NOT_FOUND = 'Could not obtain any data,make sure the repository url is good and you have access to it'


class RepoNotFound(Exception):
    pass


class ApiError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.message, self.status = message, status


# Create your views here.
@require_http_methods(["POST","GET"])
@csrf_exempt
def analyze(request):
    try:
        analysis, cache = load_analysis(json.loads(request.body))
        return JsonResponse({**summary(analysis), 'cache': cache})
    except ApiError as e:
        return JsonResponse({'message': e.message}, status=e.status)
    except Exception as e:
        logging.getLogger(__name__).exception("analyze failed.Cause:"+str(e))
        return JsonResponse({'message':'Internal server error'},status=500)


@require_http_methods(["POST"])
@csrf_exempt
def unknowns(request):
    """The next place below the client's path where the parsed code stops knowing (analysis/explore.py).

    Body: repo_url, branch or commit, path (node ids, caller first), optionally selected (a node on the path).
    Walks the cached graph only: no GitHub call when `commit` is given, never an LLM call.
    """
    try:
        body = json.loads(request.body)
        path, selected = body.get('path'), body.get('selected')
        if not isinstance(path, list) or not path or len(path) > 500 or not all(isinstance(n, str) for n in path):
            return JsonResponse({'message': 'path must be a list of node ids, caller first'}, status=400)
        if selected is not None and not isinstance(selected, str):
            return JsonResponse({'message': 'selected must be a node id'}, status=400)
        analysis, cache = load_analysis(body)
        graph = build_graph(analysis.extraction.symbols, analysis.extraction.call_sites, analysis.resolution.edges)
        rule = stop_rule(analysis.extraction.usings, analysis.packages, analysis.extraction.symbols)
        try:
            found = walk(graph, path, rule, selected)
        except PathError as e:
            return JsonResponse({'message': f'{e}. Is the path from commit {analysis.commit}?'}, status=400)
        response = {
            'commit': analysis.commit,
            'start': found.root,
            'continued_after': found.continued_after,
            'path': [node_json(graph, caller, node) for caller, node in zip([None, *found.path], found.path)],
            'stop': None,
            'done': found.stop is None,
            'cache': cache,
        }
        if found.stop is None:
            response['message'] = f'Nothing unknown below {found.root} except .NET and library code.'
        else:
            caller = found.path[-2]
            edge = graph.edges[caller, found.stop]
            unknown = rule(found.stop, graph.nodes[found.stop], edge)
            reports = {p.package: p for p in analysis.packages}
            response['stop'] = {
                **node_json(graph, caller, found.stop),
                'reason': edge['calls'][0]['reason'],
                'unknown': unknown.kind,  # "resolver": we couldn't work it out; "package": code we didn't download
                'points_into': [reports[name].model_dump(include={'package', 'version', 'status', 'reason'})
                                for name in unknown.points_into],
            }
        return JsonResponse(response)
    except ApiError as e:
        return JsonResponse({'message': e.message}, status=e.status)
    except Exception as e:
        logging.getLogger(__name__).exception("unknowns failed.Cause:"+str(e))
        return JsonResponse({'message':'Internal server error'},status=500)


@require_http_methods(["POST"])
@csrf_exempt
def docs(request):
    """A function's doc at one depth level (1 "like I'm five" ... 5 "35 years in"), every sentence cited.

    Body: repo_url, branch or commit, function_id, level, optional fresh (true: write a new doc even if one is
    cached). Cached docs are free; new ones spend today's per-repository and total budgets (api/budget.py).

    Temporary, while the language adapters are tested: with DEBUG on, a new doc is written only when the body
    has "generate_response": true (the frontend sends it from the generate button). Otherwise only cached docs
    are served, and a missing one answers 403 with code "generate_response_required". Remove after testing.
    """
    try:
        body = json.loads(request.body)
        function_id, level, fresh = body.get('function_id'), body.get('level', 3), body.get('fresh', False)
        generate = body.get('generate_response', False)
        if type(fresh) is not bool:
            return JsonResponse({'message': 'fresh must be true or false'}, status=400)
        if type(generate) is not bool:
            return JsonResponse({'message': 'generate_response must be true or false'}, status=400)
        if not isinstance(function_id, str) or not function_id:
            return JsonResponse({'message': 'function_id must be a node id from the analysis'}, status=400)
        if type(level) is not int or level not in LEVELS:
            return JsonResponse({'message': f'level must be one of {sorted(LEVELS)}'}, status=400)
        analysis, _ = load_analysis(body)
        symbol = next((s for s in analysis.extraction.symbols if s.id == function_id), None)
        if symbol is None or symbol.kind not in FUNCTION_KINDS:
            return JsonResponse({'message': f'{function_id!r} is not a function in commit {analysis.commit}'}, status=400)
        try:
            doc, cache, budget = document(analysis, function_id, level, fresh=fresh,
                                          may_generate=generate or not settings.DEBUG)
        except GenerationNotRequested:
            return JsonResponse({'message': 'No explanation is written for this level yet. In debug mode, Gemini '
                                            'is asked only when you press Generate explanation.',
                                 'code': 'generate_response_required'}, status=403)
        except OverBudget as e:
            limit = 'this repository' if e.info['limit'] == 'repository' else 'the whole app'
            return JsonResponse({'message': f"Today's budget of new docs for {limit} is used up; docs already "
                                            f"written still load. It resets at {e.info['resets']}.", **e.info}, status=429)
        except AllModelsBusy as e:
            return JsonResponse({'message': "Every model that can write this doc is out of free quota for now; "
                                            f"docs already written still load. Try again after {e.info['retry_at']}.",
                                 **e.info}, status=429)
        except LLMUnavailable as e:
            logging.getLogger(__name__).warning("docs: Gemini failed: %s", e)
            return JsonResponse({'message': 'Gemini did not answer, try again later'}, status=502)
        return JsonResponse({**doc.model_dump(), 'level_name': LEVELS[level].name, 'cache': cache, 'budget': budget})
    except ApiError as e:
        return JsonResponse({'message': e.message}, status=e.status)
    except Exception as e:
        logging.getLogger(__name__).exception("docs failed.Cause:"+str(e))
        return JsonResponse({'message':'Internal server error'},status=500)


@require_http_methods(["POST"])
@csrf_exempt
def tree(request):
    """Functions with their call trees, for the page: Program.cs's functions, or the one `root` names.

    Body: repo_url, branch or commit, optional root (a function id), optional depth (1-8, default 4).
    """
    try:
        body = json.loads(request.body)
        root, depth = body.get('root'), body.get('depth', 4)
        if type(depth) is not int or not 1 <= depth <= 8:
            return JsonResponse({'message': 'depth must be a whole number from 1 to 8'}, status=400)
        analysis, cache = load_analysis(body)
        symbols = {s.id: s for s in analysis.extraction.symbols}
        if root is not None and (not isinstance(root, str) or root not in symbols
                                 or symbols[root].kind not in FUNCTION_KINDS):
            return JsonResponse({'message': f'{root!r} is not a function in commit {analysis.commit}'}, status=400)
        graph = build_graph(analysis.extraction.symbols, analysis.extraction.call_sites, analysis.resolution.edges)
        rule = stop_rule(analysis.extraction.usings, analysis.packages, analysis.extraction.symbols)
        builder = TreeBuilder(graph, symbols, rule, depth)
        roots = [root] if root else program_functions(analysis.extraction.symbols, analysis.resolution.entry_points)
        return JsonResponse({'repo': analysis.repo, 'commit': analysis.commit, 'cache': cache,
                             'roots': [builder.tree(r) for r in roots], **summary(analysis)})
    except ApiError as e:
        return JsonResponse({'message': e.message}, status=e.status)
    except Exception as e:
        logging.getLogger(__name__).exception("tree failed.Cause:"+str(e))
        return JsonResponse({'message':'Internal server error'},status=500)


def load_analysis(body: dict) -> tuple[Analysis, str]:
    """The analysis the body names, from the cache or computed now; raises ApiError with the HTTP answer."""
    repo_url = body.get('repo_url','')
    if len(repo_url) == 0:
        raise ApiError('Repo url cannot be null', 400)
    ref = body.get('commit') or body.get('branch', '')  # `commit` pins the analysis the client is looking at
    if len(ref) == 0:
        raise ApiError('Branch name cannot be null', 400)
    splitted = repo_url.split('/')
    if len(splitted)!=5:
        raise ApiError(NOT_FOUND, 404)
    owner, repo = splitted[3:]
    try:
        commit = resolve_commit(owner, repo, ref)  # the branch moves; the commit is the cache key
        if commit is None:
            raise ApiError(NOT_FOUND, 404)
        # Cache-aside (api/cache.py): memory, then Vercel's runtime cache, else analyze and store.
        limit = settings.MAX_PACKAGES  # part of the key: another limit gives another graph
        return ANALYSES.get_or_compute(
            f'{owner}/{repo}@{commit}:packages={limit}'.lower(), lambda: run_analysis(owner, repo, commit, limit),
            # a package that failed may have hit a rate limit: retry soon instead of keeping it for a week
            ttl=lambda a: 10 * MINUTE if any(p.status == 'failed' for p in a.packages) else None)
    except RepoNotFound:
        raise ApiError(NOT_FOUND, 404)
    except (GitHubUnavailable, zipfile.BadZipFile):  # e.g. a 403 rate limit, or an error page instead of a zip
        raise ApiError('GitHub did not return the repository archive, try again later', 502)


def node_json(graph, caller: str | None, node: str) -> dict:
    """One step of a path: the node, and the call that led to it from `caller`."""
    data = graph.nodes[node]
    item = {'id': node, 'name': data.get('name'), 'kind': data.get('kind'), 'origin': data.get('origin'),
            'package': data.get('package'), 'file': data.get('file'), 'line': data.get('line')}
    if data.get('kind') == 'unresolved':  # "?file:line:col": the call site is where it lives
        item['file'], line, _ = node[1:].rsplit('#', 1)[0].rsplit(':', 2)
        item['line'] = int(line)
    if caller is not None:
        edge = graph.edges[caller, node]
        item['via'] = {'resolution': edge['resolution'], 'calls': edge['calls']}
    return item


def run_analysis(owner: str, repo: str, commit: str, max_packages: int) -> Analysis:
    """Download one commit and build its call-graph data: steps 8-13 of docs/pipeline-sequence.md."""
    result = fetch_github_zipball(owner, repo, commit)
    if result == {}:
        raise RepoNotFound(f'{owner}/{repo}@{commit}')
    repo_files = get_zipball_content(result)
    # C# goes to the deep adapter; the languages in generic.VERIFIED to the generic tier. Others are only
    # detected and counted (repo_files.census).
    csharp = {path: data for path, data in repo_files.files.items() if repo_files.languages.get(path) == 'csharp'}
    project = extract(csharp)
    resolution = resolve(project)
    # Framework expansion: parse the packages the unresolved calls point into, then resolve again.
    libraries, packages = expand_packages(csharp, project, resolution, HttpSources(), PACKAGES, max_packages)
    merged = Extraction.merged(project, *libraries) if libraries else project
    if libraries:
        resolution = resolve(merged)
    others = generic.extract(repo_files.files, repo_files.languages)
    if others.symbols:
        others_resolution = generic.resolve(others)
        merged = Extraction.merged(merged, others)
        resolution = Resolution(edges=resolution.edges + others_resolution.edges,
                                registrations=resolution.registrations,
                                entry_points={**resolution.entry_points, **others_resolution.entry_points})
    return Analysis(repo=f'{owner}/{repo}', commit=commit, files=len(repo_files.files), skipped=repo_files.skipped,
                    languages=repo_files.census,
                    files_with_errors=project.files_with_errors + others.files_with_errors, extraction=merged,
                    resolution=resolution, packages=packages)


def summary(analysis: Analysis) -> dict:
    symbols, call_sites = analysis.extraction.symbols, analysis.extraction.call_sites
    resolution = analysis.resolution
    project_ids = {s.id for s in symbols if s.origin == 'project'}
    project_edges = [e for e in resolution.edges if e.caller_id in project_ids]
    callers = {c.id: c.caller_id for c in call_sites}
    graph = build_graph(symbols, call_sites, resolution.edges)
    return {
        'repo': analysis.repo,
        'commit': analysis.commit,
        'counts': {
            'files': analysis.files,
            'symbols': len(project_ids),
            'call_sites': sum(c.kind != 'ref' and c.caller_id in project_ids for c in call_sites),
            'edges': {label: sum(e.resolution == label for e in project_edges)  # calls made by project code
                      for label in ('resolved', 'heuristic', 'unresolved')},
            # library code has its own registrations and entry points (YARP's middleware): not counted
            'registrations': sum(callers.get(r.call_site_id) in project_ids for r in resolution.registrations),
            'entry_points': sum(e in project_ids for e in resolution.entry_points),
            'recursive': len(recursive(graph) & project_ids),
            'library_symbols': len(symbols) - len(project_ids),
        },
        'packages': [p.model_dump() for p in analysis.packages],
        'languages': analysis.languages,  # bytes of source per language, analyzed or not
        'analyzed_languages': sorted({s.language for s in symbols if s.origin == 'project'}),
        'skipped': analysis.skipped,
        'files_with_errors': analysis.files_with_errors,
    }


@require_http_methods(["GET"])
def quota(request):
    """Each Gemini model's limits, our count of today's requests, and whether it can be used right now.

    Counts are our own (Google doesn't report what is left) and approximate across instances; days are Pacific.
    """
    return JsonResponse({'models': QUOTA.status()})


@require_http_methods(["POST"])
@csrf_exempt
def files(request):
    """The project's files that declare functions, each with its functions, for picking a graph's root.

    Body: repo_url, branch or commit. Read from the cached analysis: no new parsing and no Gemini.
    """
    try:
        body = json.loads(request.body)
        analysis, cache = load_analysis(body)
        return JsonResponse({'repo': analysis.repo, 'commit': analysis.commit, 'cache': cache,
                             'files': project_files(analysis.extraction.symbols, analysis.resolution.entry_points)})
    except ApiError as e:
        return JsonResponse({'message': e.message}, status=e.status)
    except Exception as e:
        logging.getLogger(__name__).exception("files failed.Cause:" + str(e))
        return JsonResponse({'message': 'Internal server error'}, status=500)


@require_http_methods(["POST"])
@csrf_exempt
def source(request):
    """The text of one of the project's source files at the analyzed commit, for showing a function's code.

    Body: repo_url, branch or commit, path (a file /api/files lists). Read from raw.githubusercontent.com
    and cached per file, like the docs' evidence. Only files the analysis parsed are served.
    """
    try:
        body = json.loads(request.body)
        path = body.get('path')
        if not isinstance(path, str) or not path:
            return JsonResponse({'message': 'path must be a file from /api/files'}, status=400)
        analysis, _ = load_analysis(body)
        symbol = next((s for s in analysis.extraction.symbols if s.origin == 'project' and s.location.file == path), None)
        if symbol is None:
            return JsonResponse({'message': f'{path!r} is not a source file of commit {analysis.commit}'}, status=400)
        text = read_file_for(analysis)(symbol)
        if text is None:
            return JsonResponse({'message': 'GitHub did not serve this file, try again later'}, status=502)
        return JsonResponse({'path': path, 'commit': analysis.commit, 'text': text})
    except ApiError as e:
        return JsonResponse({'message': e.message}, status=e.status)
    except Exception as e:
        logging.getLogger(__name__).exception("source failed.Cause:" + str(e))
        return JsonResponse({'message': 'Internal server error'}, status=500)
