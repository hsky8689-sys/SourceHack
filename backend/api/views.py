import io
import json
import logging

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_http_methods

from api.utils import fetch_github_zipball, get_zipball_content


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
        bytes = io.BytesIO(result)
        # decompose it
        result = get_zipball_content(bytes)
        return JsonResponse({'message':''})
    except Exception as e:
        logging.getLogger(__name__).exception("analyze failed.Cause:"+str(e))
        return JsonResponse({'message':'Internal server error'},status=500)