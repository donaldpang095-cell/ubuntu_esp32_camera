from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Avg, Max, Min, Q
from django.utils import timezone
from datetime import timedelta
from .models import RecognitionSession, RecognitionImage, RecognitionObject, BinCapacityReading, BinStateEvent, BinCalibration
import json

def dashboard(request):
    """主仪表板"""
    now = timezone.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    
    stats = {
        'total_sessions': RecognitionSession.objects.count(),
        'today_sessions': RecognitionSession.objects.filter(started_at__gte=today).count(),
        'yesterday_sessions': RecognitionSession.objects.filter(started_at__gte=yesterday, started_at__lt=today).count(),
        'success_sessions': RecognitionSession.objects.filter(status='completed').count(),
        'avg_confidence': RecognitionSession.objects.filter(status='completed').aggregate(Avg('final_confidence'))['final_confidence__avg'] or 0,
    }
    
    recent_sessions = RecognitionSession.objects.all().order_by('-started_at')[:10]
    
    # 垃圾桶状态
    bin_status = []
    for class_id in range(4):
        latest = BinCapacityReading.objects.filter(class_id=class_id).order_by('-recorded_at').first()
        if latest:
            bin_status.append({
                'class_id': class_id,
                'class_name': latest.class_name,
                'fill_percent': latest.fill_percent or 0,
                'status': latest.status,
                'distance_cm': latest.distance_cm,
            })
    
    context = {
        'stats': stats,
        'recent_sessions': recent_sessions,
        'bin_status': bin_status,
    }
    return render(request, 'records/dashboard.html', context)


def session_list(request):
    """识别会话列表"""
    sessions = RecognitionSession.objects.all().order_by('-started_at')
    
    # 过滤
    status = request.GET.get('status')
    final_class = request.GET.get('class')
    
    if status:
        sessions = sessions.filter(status=status)
    if final_class:
        sessions = sessions.filter(final_class=final_class)
    
    # 分页
    page = int(request.GET.get('page', 1))
    page_size = 20
    total = sessions.count()
    start = (page - 1) * page_size
    items = sessions[start:start+page_size]
    
    context = {
        'sessions': items,
        'total': total,
        'page': page,
        'page_size': page_size,
        'has_next': (page * page_size) < total,
        'has_prev': page > 1,
    }
    return render(request, 'records/session_list.html', context)


def session_detail(request, session_id):
    """识别会话详情"""
    session = get_object_or_404(RecognitionSession, id=session_id)
    images = RecognitionImage.objects.filter(session_id=session_id).order_by('attempt_no')

    # Pretty-print the vote JSON
    vote_json_pretty = ''
    if session.vote_result_json:
        try:
            obj = session.vote_result_json if isinstance(session.vote_result_json, dict) else json.loads(session.vote_result_json)
            vote_json_pretty = json.dumps(obj, indent=2, ensure_ascii=False)
        except (json.JSONDecodeError, TypeError):
            vote_json_pretty = str(session.vote_result_json)

    # Attach objects to each image for display
    image_list = []
    for img in images:
        objects = RecognitionObject.objects.filter(image_id=img.id)
        image_list.append({'image': img, 'objects': objects})

    context = {
        'session': session,
        'images': image_list,
        'vote_json_pretty': vote_json_pretty,
    }
    return render(request, 'records/session_detail.html', context)


def bin_capacity(request):
    """垃圾桶容量监控"""
    # 最新的每个桶的状态
    latest_readings = {}
    for class_id in range(4):
        latest = BinCapacityReading.objects.filter(class_id=class_id).order_by('-recorded_at').first()
        if latest:
            latest_readings[class_id] = latest
    
    # 状态事件
    state_events = BinStateEvent.objects.all().order_by('-started_at')[:50]
    
    # 标定数据
    calibrations = {cal.class_id: cal for cal in BinCalibration.objects.all()}
    
    context = {
        'latest_readings': latest_readings,
        'state_events': state_events,
        'calibrations': calibrations,
    }
    return render(request, 'records/bin_capacity.html', context)


@require_http_methods(["GET"])
def api_sessions(request):
    """API: 获取识别记录列表 (JSON)"""
    limit = min(int(request.GET.get('limit', 100)), 1000)
    offset = int(request.GET.get('offset', 0))
    
    sessions = RecognitionSession.objects.all().order_by('-started_at')[offset:offset+limit]
    
    data = {
        'count': RecognitionSession.objects.count(),
        'results': [
            {
                'id': s.id,
                'final_class': s.final_class,
                'final_class_id': s.final_class_id,
                'final_confidence': s.final_confidence,
                'status': s.status,
                'image_count': s.image_count,
                'started_at': s.started_at.isoformat(),
                'completed_at': s.completed_at.isoformat() if s.completed_at else None,
                'processing_ms': s.processing_ms,
            }
            for s in sessions
        ]
    }
    return JsonResponse(data)


@require_http_methods(["GET"])
def api_bins(request):
    """API: 获取垃圾桶容量数据 (JSON)"""
    # 最新的每个桶的读数
    readings = {}
    for class_id in range(4):
        latest = BinCapacityReading.objects.filter(class_id=class_id).order_by('-recorded_at').first()
        if latest:
            readings[class_id] = {
                'class_id': class_id,
                'class_name': latest.class_name,
                'distance_cm': latest.distance_cm,
                'fill_percent': latest.fill_percent,
                'status': latest.status,
                'recorded_at': latest.recorded_at.isoformat(),
            }
    
    # 历史数据 (过去24小时)
    now = timezone.now()
    yesterday = now - timedelta(hours=24)
    history = BinCapacityReading.objects.filter(recorded_at__gte=yesterday).order_by('recorded_at')
    
    history_data = {
        0: [], 1: [], 2: [], 3: []
    }
    for reading in history:
        history_data[reading.class_id].append({
            'time': reading.recorded_at.isoformat(),
            'distance_cm': reading.distance_cm,
            'fill_percent': reading.fill_percent,
            'status': reading.status,
        })
    
    # 状态事件 (过去7天)
    week_ago = now - timedelta(days=7)
    events = BinStateEvent.objects.filter(started_at__gte=week_ago).order_by('-started_at')
    
    events_data = [
        {
            'class_id': e.class_id,
            'class_name': e.class_name,
            'state': e.state,
            'started_at': e.started_at.isoformat(),
            'ended_at': e.ended_at.isoformat() if e.ended_at else None,
        }
        for e in events
    ]
    
    return JsonResponse({
        'latest': readings,
        'history': history_data,
        'events': events_data,
    })
