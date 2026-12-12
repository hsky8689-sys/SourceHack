import json
import logging
import zipfile

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from analysis.csharp import extract, resolve
from analysis.csharp.packages import expand_packages
from analysis.graph import build_graph, recursive
from api.sources import HttpSources
from api.utils import fetch_github_zipball, get_zipball_content
from sourcehack2026.models import Extraction


# Create your views here.
@require_http_methods(["POST","GET"])
@csrf_exempt
def analyze(request):
    try:
        body = json.loads(request.body)
        repo_url = body.get('repo_url','')
        if len(repo_url) == 0:
            return JsonResponse({'message': 'Repo url cannot be null'}, status=400)
        branch = body.get('branch', '')
        if len(branch) == 0:
            return JsonResponse({'message': 'Branch name cannot be null'}, status=400)
        splitted = repo_url.split('/')
        if len(splitted)!=5:
            return JsonResponse(
                {'message': 'Could not obtain any data,make sure the repository url is good and you have access to it'},
                status=404)
        owner, repo = splitted[3:]
        result = fetch_github_zipball(owner,repo,branch)
        if result == {}:
            return JsonResponse({'message':'Could not obtain any data,make sure the repository url is good and you have access to it'},status=404)
        try:
            repo_files = get_zipball_content(result)
        except zipfile.BadZipFile:  # GitHub answered with an error page, e.g. a 403 rate limit
            return JsonResponse({'message': 'GitHub did not return the repository archive, try again later'}, status=502)
        project = extract(repo_files.files)
        resolution = resolve(project)
        # Framework expansion: parse the packages the unresolved calls point into, then resolve again.
        libraries, packages = expand_packages(repo_files.files, project, resolution, HttpSources())
        merged = Extraction.merged(project, *libraries) if libraries else project
        if libraries:
            resolution = resolve(merged)
        graph = build_graph(merged.symbols, merged.call_sites, resolution.edges)
        project_ids = {s.id for s in project.symbols}
        project_edges = [e for e in resolution.edges if e.caller_id in project_ids]
        return JsonResponse({
            'repo': f'{owner}/{repo}',
            'commit': repo_files.commit,
            'counts': {
                'files': len(repo_files.files),
                'symbols': len(project.symbols),
                'call_sites': sum(c.kind != 'ref' for c in project.call_sites),
                'edges': {label: sum(e.resolution == label for e in project_edges)  # calls made by project code
                          for label in ('resolved', 'heuristic', 'unresolved')},
                'registrations': len(resolution.registrations),
                'entry_points': len(resolution.entry_points),
                'recursive': len(recursive(graph)),
                'library_symbols': len(merged.symbols) - len(project.symbols),
            },
            'packages': [p.model_dump() for p in packages],
            'skipped': repo_files.skipped,
            'files_with_errors': project.files_with_errors,
        })
    except Exception as e:
        logging.getLogger(__name__).exception("analyze failed.Cause:"+str(e))
        return JsonResponse({'message':'Internal server error'},status=500)