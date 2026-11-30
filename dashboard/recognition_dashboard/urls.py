from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.views.static import serve
import os

# Resolve the output directory from the parent project
_OUTPUT_ROOT = os.path.join(settings.BASE_DIR.parent, 'output')

urlpatterns = [
    path('admin/', admin.site.urls),
    path('output/<path:path>', serve, {'document_root': _OUTPUT_ROOT}, name='serve_output'),
    path('', include('records.urls')),
]
