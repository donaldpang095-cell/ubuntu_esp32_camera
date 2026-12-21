from django.urls import path
from . import views

app_name = 'records'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('sessions/', views.session_list, name='session_list'),
    path('sessions/<str:session_id>/', views.session_detail, name='session_detail'),
    path('bins/', views.bin_capacity, name='bin_capacity'),
    path('api/sessions/', views.api_sessions, name='api_sessions'),
    path('api/bins/', views.api_bins, name='api_bins'),
]
