from django.urls import path
from .views import analyze
app_name = 'api'
urlpatterns = [
    path('analysis',analyze)
]