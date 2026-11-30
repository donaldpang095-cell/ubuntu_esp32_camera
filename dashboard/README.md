# 垃圾分类识别仪表板

Django Web 仪表板,用于查看识别记录、识别详情和容量监控。

## 启动

```bash
cd dashboard
python manage.py runserver 0.0.0.0:8000
```

访问:
- 前端: http://localhost:8000/
- 管理后台: http://localhost:8000/admin/
  - 用户名: admin
  - 密码: admin123

## 功能

### 仪表板 (/)
- 总识别次数、今日/昨日识别数
- 成功完成数、平均置信度
- 垃圾桶容量状态卡片
- 最近识别记录表格

### 识别记录 (/sessions/)
- 识别会话列表,按时间倒序
- 按状态和分类结果筛选
- 分页浏览(每页20条)
- 点击进入详情页

### 会话详情 (/sessions/<id>/)
- 完整会话信息(ID、分类、置信度、状态、耗时)
- 投票结果(JSON)
- 该会话的所有识别图像列表

### 容量监控 (/bins/)
- 四个垃圾桶的最新容量(距离cm、填充百分比)
- 垃圾桶标定参数(空/满距离)
- 状态事件历史(空/满/故障)

## 数据来源

仪表板读取以下表:
- `recognition_session` - 识别会话
- `recognition_image` - 识别图像
- `recognition_object` - 识别对象
- `bin_capacity_reading` - 容量读数
- `bin_state_event` - 状态事件
- `bin_calibration` - 容量标定

数据由 `esp32_dual_camera_capture.py` 和容量监控脚本填充。

## API 端点

- GET `/api/sessions/` - 识别记录 JSON API
- GET `/api/bins/` - 容量数据 JSON API
