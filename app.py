import os
import sqlite3
import random
import requests
import re  # 移到文件顶部
from datetime import datetime, date
from flask import Flask, request, jsonify, send_from_directory, session
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
CORS(app)
# 设置 secret_key（生产环境请使用强随机字符串）
app.secret_key = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')

# 从环境变量读取 API Key
API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
API_URL = "https://api.siliconflow.cn/v1/chat/completions"

if not API_KEY:
    print("警告：未设置 DEEPSEEK_API_KEY 环境变量！")
    print("请在系统环境变量中添加 DEEPSEEK_API_KEY=你的Key")

# 塔罗牌库
TAROT_CARDS = [
    "愚人", "魔术师", "女祭司", "皇后", "皇帝",
    "教皇", "恋人", "战车", "力量", "隐者",
    "命运之轮", "正义", "倒吊人", "死神", "节制",
    "恶魔", "塔", "星星", "月亮", "太阳", "审判", "世界"
]

# ------------------- 数据库初始化 -------------------
def init_db():
    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()
    # 创建日志表（如果不存在）
    c.execute('''
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT,
            ip TEXT,
            question TEXT,
            card TEXT,
            reading TEXT,
            timestamp TEXT,
            full_accessed INTEGER DEFAULT 0,
            favorite INTEGER DEFAULT 0,
            user_id INTEGER
        )
    ''')
    # 为旧表添加可能缺失的字段
    try:
        c.execute("ALTER TABLE logs ADD COLUMN device_id TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE logs ADD COLUMN reading TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE logs ADD COLUMN favorite INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE logs ADD COLUMN user_id INTEGER")
    except sqlite3.OperationalError:
        pass

    # 创建每日运势表（包含 user_id 字段）
    c.execute('''
        CREATE TABLE IF NOT EXISTS daily_fortune (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT,
            user_id INTEGER,
            date TEXT,
            card TEXT,
            reading TEXT,
            created_at TEXT
        )
    ''')

    # 创建用户表
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            email TEXT,
            created_at TEXT
        )
    ''')

    conn.commit()
    conn.close()

init_db()

# ------------------- 工具函数 -------------------
def get_client_ip():
    """获取客户端真实IP（考虑代理）"""
    if request.headers.get('X-Forwarded-For'):
        return request.headers.get('X-Forwarded-For').split(',')[0].strip()
    return request.remote_addr

def get_device_id():
    """从请求头获取设备ID（前端生成）"""
    return request.headers.get('X-Device-ID', 'unknown')

def draw_cards(count):
    """从牌库中随机抽取不重复的 count 张牌"""
    return random.sample(TAROT_CARDS, count)

def check_rate_limit(ip):
    """检查IP当日抽牌次数是否超过10次"""
    today_str = date.today().isoformat()
    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()
    c.execute(
        "SELECT COUNT(*) FROM logs WHERE ip = ? AND date(timestamp) = ?",
        (ip, today_str)
    )
    count = c.fetchone()[0]
    conn.close()
    return count < 10

def format_reading(text):
    """格式化AI返回的文本：将 **加粗** 转换为 <strong>，换行符转换为 <br>"""
    text = re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', text)
    text = text.replace('\n\n', '<br><br>').replace('\n', '<br>')
    return text

# ------------------- 路由 -------------------
@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/api/draw', methods=['POST'])
def draw_card():
    data = request.json
    question = data.get('question', '我的运势如何')
    spread = data.get('spread', 'single')
    style = data.get('style', 'poetic')
    ip = get_client_ip()
    device_id = get_device_id()

    # 1. 限流检查
    if not check_rate_limit(ip):
        return jsonify({
            "success": False,
            "error": "今日免费次数（10次）已用完，请明天再来或解锁更多服务"
        }), 429

    # 2. 根据牌阵抽取对应数量的牌
    if spread == 'single':
        cards = [random.choice(TAROT_CARDS)]
    elif spread == 'three':
        cards = draw_cards(3)
    elif spread == 'celtic':
        cards = draw_cards(10)
    else:
        return jsonify({"success": False, "error": "不支持的牌阵"}), 400

    # 3. 风格映射
    style_text = {
        'poetic': '用诗意、神秘的风格',
        'practical': '用实用、理性的风格',
        'romantic': '用浪漫、温柔的风格'
    }.get(style, '用诗意、神秘的风格')

    # 4. 构建不同牌阵的提示词
    if spread == 'single':
        card = cards[0]
        prompt = f"""你是神秘塔罗师。{style_text}用户抽到【{card}】牌，问："{question}"。
用80字内给出解读，结尾暗示付费可看爱情/事业/财运三方牌阵。"""
    elif spread == 'three':
        past, present, future = cards
        prompt = f"""你是神秘塔罗师。{style_text}用户抽到三张牌：
过去【{past}】、现在【{present}】、未来【{future}】，问："{question}"。
请分别解读每张牌的含义，并串联成一个完整的故事，每张牌解读20字左右，最后暗示付费可看更详细的爱情/事业/财运三方牌阵。"""
    elif spread == 'celtic':
        positions = [
            "现状", "阻碍", "过去", "未来", "目标",
            "近期未来", "态度", "环境", "希望与恐惧", "结果"
        ]
        card_list = "\n".join([f"{i+1}. {positions[i]}：{cards[i]}" for i in range(10)])
        prompt = f"""你是神秘塔罗师。{style_text}用户抽到凯尔特十字牌阵，共10张牌，位置含义如下：
{card_list}
用户问："{question}"。
请按顺序解读每张牌在对应位置的含义，并给出综合建议，总字数控制在200字以内，结尾暗示付费可看更详细的爱情/事业/财运三方牌阵。"""

    # 5. 调用DeepSeek API
    try:
        resp = requests.post(
            API_URL,
            headers={
                "Authorization": f"Bearer {API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": "deepseek-ai/DeepSeek-V2.5",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 500 if spread == 'celtic' else (300 if spread == 'three' else 150)
            },
            timeout=30
        )

        result = resp.json()
        reading = result['choices'][0]['message']['content']
        reading = format_reading(reading)

        # 6. 记录日志
        user_id = session.get('user_id')
        conn = sqlite3.connect('tarot_logs.db')
        c = conn.cursor()
        c.execute(
            "INSERT INTO logs (device_id, user_id, ip, question, card, reading, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (device_id, user_id, ip, question, ','.join(cards), reading, datetime.now().isoformat())
        )
        conn.commit()
        conn.close()

        return jsonify({
            "success": True,
            "cards": cards,
            "reading": reading,
            "upgrade": "🔮 解锁三方牌阵（爱情/事业/财运）9.9元"
        })

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/full-reading', methods=['POST'])
def full_reading():
    data = request.json
    card = data.get('card')
    question = data.get('question')
    ip = get_client_ip()

    prompt = f"""【{card}】牌三方运势解读。问题："{question}"。
分三部分，每部分带emoji：

💕 爱情运势：
💼 事业发展：
💰 财运状况：

每部分60字，诗意神秘风格。"""

    max_retries = 2
    for attempt in range(max_retries):
        try:
            resp = requests.post(
                API_URL,
                headers={
                    "Authorization": f"Bearer {API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": "deepseek-ai/DeepSeek-V2.5",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 400
                },
                timeout=30
            )
            result = resp.json()
            full = result['choices'][0]['message']['content']
            full = format_reading(full)
            break
        except requests.exceptions.Timeout:
            if attempt == max_retries - 1:
                return jsonify({"success": False, "error": "服务器响应超时，请稍后重试"}), 504
            continue
        except Exception as e:
            return jsonify({"success": False, "error": str(e)}), 500

    # 更新日志：标记该IP最近一条未解锁记录为已解锁
    try:
        conn = sqlite3.connect('tarot_logs.db')
        c = conn.cursor()
        c.execute(
            "SELECT id FROM logs WHERE ip = ? AND full_accessed = 0 ORDER BY timestamp DESC LIMIT 1",
            (ip,)
        )
        row = c.fetchone()
        if row:
            c.execute("UPDATE logs SET full_accessed = 1 WHERE id = ?", (row[0],))
            conn.commit()
        conn.close()
    except Exception as e:
        print(f"日志更新失败: {e}")

    return jsonify({
        "success": True,
        "full_reading": full,
        "demo_notice": "【演示模式】真实项目需接入支付"
    })

@app.route('/api/history', methods=['GET'])
def get_history():
    user_id = session.get('user_id')
    device_id = get_device_id()
    page = int(request.args.get('page', 1))
    limit = 10
    offset = (page - 1) * limit

    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()

    if user_id:
        c.execute("SELECT COUNT(*) FROM logs WHERE user_id = ?", (user_id,))
        total = c.fetchone()[0]
        c.execute('''
            SELECT id, card, question, reading, timestamp, favorite
            FROM logs WHERE user_id = ? ORDER BY timestamp DESC LIMIT ? OFFSET ?
        ''', (user_id, limit, offset))
    else:
        c.execute("SELECT COUNT(*) FROM logs WHERE device_id = ?", (device_id,))
        total = c.fetchone()[0]
        c.execute('''
            SELECT id, card, question, reading, timestamp, favorite
            FROM logs WHERE device_id = ? ORDER BY timestamp DESC LIMIT ? OFFSET ?
        ''', (device_id, limit, offset))

    rows = c.fetchall()
    conn.close()

    history = []
    for row in rows:
        history.append({
            'id': row[0],
            'card': row[1],
            'question': row[2],
            'reading': row[3],
            'timestamp': row[4],
            'favorite': bool(row[5])
        })
    return jsonify({'success': True, 'total': total, 'history': history})

@app.route('/api/favorite', methods=['POST'])
def toggle_favorite():
    data = request.json
    log_id = data.get('log_id')
    favorite = data.get('favorite', True)

    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()
    c.execute("UPDATE logs SET favorite = ? WHERE id = ?", (1 if favorite else 0, log_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/daily', methods=['GET'])
def daily_fortune():
    user_id = session.get('user_id')
    device_id = get_device_id()
    today = date.today().isoformat()

    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()

    # 优先查 user_id，否则查 device_id
    if user_id:
        c.execute('''
            SELECT card, reading FROM daily_fortune
            WHERE (user_id = ? OR (user_id IS NULL AND device_id = ?)) AND date = ?
            ORDER BY user_id DESC LIMIT 1
        ''', (user_id, device_id, today))
    else:
        c.execute('''
            SELECT card, reading FROM daily_fortune
            WHERE device_id = ? AND date = ?
        ''', (device_id, today))

    row = c.fetchone()
    if row:
        conn.close()
        return jsonify({'success': True, 'card': row[0], 'reading': row[1], 'from_cache': True})

    # 生成新运势
    card = random.choice(TAROT_CARDS)
    prompt = f"""你是神秘塔罗师。今天是{datetime.now().strftime('%Y年%m月%d日')}，为用户生成一段每日运势解读。
用户抽到【{card}】牌。请用30字以内诗意、积极的祝福语，给用户今日的提醒。"""

    try:
        resp = requests.post(
            API_URL,
            headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
            json={
                "model": "deepseek-ai/DeepSeek-V2.5",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 100
            },
            timeout=10
        )
        result = resp.json()
        reading = result['choices'][0]['message']['content']
        reading = format_reading(reading)

        # 存入数据库
        c.execute('''
            INSERT INTO daily_fortune (device_id, user_id, date, card, reading, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (device_id, user_id, today, card, reading, datetime.now().isoformat()))
        conn.commit()
        conn.close()
        return jsonify({'success': True, 'card': card, 'reading': reading, 'from_cache': False})
    except Exception as e:
        conn.close()
        return jsonify({'success': False, 'error': str(e)}), 500

# ------------------- 用户相关接口 -------------------
@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    email = data.get('email', '')

    if not username or not password:
        return jsonify({'success': False, 'error': '用户名和密码不能为空'}), 400

    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()
    c.execute("SELECT id FROM users WHERE username = ?", (username,))
    if c.fetchone():
        conn.close()
        return jsonify({'success': False, 'error': '用户名已存在'}), 400

    password_hash = generate_password_hash(password)
    c.execute('''
        INSERT INTO users (username, password_hash, email, created_at)
        VALUES (?, ?, ?, ?)
    ''', (username, password_hash, email, datetime.now().isoformat()))
    user_id = c.lastrowid
    conn.commit()

    # 将当前设备ID下的匿名记录关联到新用户
    device_id = get_device_id()
    c.execute("UPDATE logs SET user_id = ? WHERE device_id = ? AND user_id IS NULL", (user_id, device_id))
    conn.commit()
    conn.close()

    session['user_id'] = user_id
    session['username'] = username

    return jsonify({'success': True, 'user': {'id': user_id, 'username': username, 'email': email}})

@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username')
    password = data.get('password')

    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()
    c.execute("SELECT id, password_hash, email FROM users WHERE username = ?", (username,))
    row = c.fetchone()
    conn.close()

    if not row or not check_password_hash(row[1], password):
        return jsonify({'success': False, 'error': '用户名或密码错误'}), 401

    user_id = row[0]
    email = row[2]

    device_id = get_device_id()
    conn = sqlite3.connect('tarot_logs.db')
    c = conn.cursor()
    c.execute("UPDATE logs SET user_id = ? WHERE device_id = ? AND user_id IS NULL", (user_id, device_id))
    conn.commit()
    conn.close()

    session['user_id'] = user_id
    session['username'] = username

    return jsonify({'success': True, 'user': {'id': user_id, 'username': username, 'email': email}})

@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'success': True})

@app.route('/api/current-user', methods=['GET'])
def current_user():
    if 'user_id' in session:
        return jsonify({
            'success': True,
            'user': {
                'id': session['user_id'],
                'username': session['username']
            }
        })
    return jsonify({'success': False, 'user': None})

# 改成这样，生产环境不用 debug
if __name__ == '__main__':
    app.run(debug=False, host='0.0.0.0', port=5000)