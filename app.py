from flask import Flask, jsonify, request
import os
import psutil
import socket
import shutil
import subprocess
import time
import threading
from datetime import datetime
import json
from flask_cors import CORS
import firebase_admin
from firebase_admin import credentials, auth
from pymongo import MongoClient
from dotenv import load_dotenv
import ssl
import certifi
import logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logger.info("Connecting to MongoDB...")
logger.error("Token verification failed:", exc_info=True)


# Load environment variables
load_dotenv()

# Firebase initialization
if not firebase_admin._apps:
    firebase_config = {
        "type": "service_account",
        "project_id": os.getenv('FIREBASE_PROJECT_ID'),
        "private_key_id": os.getenv('FIREBASE_PRIVATE_KEY_ID'),
        "private_key": os.getenv('FIREBASE_PRIVATE_KEY', '').replace('\\n', '\n'),
        "client_email": os.getenv('FIREBASE_CLIENT_EMAIL'),
        "client_id": os.getenv('FIREBASE_CLIENT_ID'),
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
        "client_x509_cert_url": os.getenv('FIREBASE_CLIENT_X509_CERT_URL')
    }

    try:
        if os.path.exists("serviceAccountKey.json"):
            cred = credentials.Certificate("serviceAccountKey.json")
        else:
            cred = credentials.Certificate(firebase_config)

        firebase_admin.initialize_app(cred)
    except Exception as e:
        print("Firebase init failed:", str(e))


# MongoDB connection
mongo_uri = os.getenv("MONGO_URI")
mongo_client = MongoClient(
    mongo_uri,
    tls=True,
    tlsCAFile=certifi.where(),
    serverSelectionTimeoutMS=30000
)

try:
    mongo_client.admin.command('ping')  # 🔥 VALIDATES SSL connection
    logger.info("✅ Successfully connected to MongoDB")
except Exception as e:
    logger.error("❌ MongoDB connection failed", exc_info=True)
    raise SystemExit("🚫 Could not connect to MongoDB. Exiting...")

db = mongo_client["pixit_users"]
users_collection = db["users"]

# Flask app setup
app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": os.getenv("FRONTEND_URL")}})

# Store detected issues for the session
detected_issues = []
scheduled_tasks = []

@app.route('/api/auth/register', methods=['POST'])
def register_user():
    try:
        data = request.json
        uid = data.get('uid')
        email = data.get('email')

        if not email or not uid:
            return jsonify({"success": False, "error": "Missing email or uid"}), 400

        existing = users_collection.find_one({"uid": uid})
        if not existing:
            users_collection.insert_one({
                "uid": uid,
                "email": email,
                "registered_at": datetime.now().isoformat()
            })

        return jsonify({"success": True, "message": "User registered"})
    except Exception as e:
        print("Registration error:", str(e))
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/auth/login', methods=['POST'])
def login_user():
    ...
    payment_status = user.get("payment_status", "unpaid")
    return jsonify({
        "success": True,
        "uid": uid,
        "email": user["email"],
        "payment_status": payment_status
    })

    
@app.route('/api/auth/verify-token', methods=['POST'])
def verify_token():
    try:
        token = request.json.get('token')
        if not token:
            return jsonify({"success": False, "error": "Missing token"}), 400

        # ✅ Decode Firebase token
        decoded = auth.verify_id_token(token)
        uid = decoded['uid']
        email = decoded.get('email')

        # ✅ Sync with MongoDB if missing
        user = users_collection.find_one({'uid': uid})
        if not user:
            users_collection.insert_one({
                'uid': uid,
                'email': email,
                'created_at': datetime.utcnow().isoformat(),
                'status': 'active',
                'is_paid': False
            })
        else:
            # Optional: update email if missing
            if not user.get('email'):
                users_collection.update_one({'uid': uid}, {'$set': {'email': email}})

        # ✅ Fetch user again to be safe
        user = users_collection.find_one({'uid': uid})

        return jsonify({
            'success': True,
            'uid': uid,
            'email': email,
            'status': user.get('status', 'active'),
            'role': 'admin' if email == 'admin@pixit.com' else 'user',
            'payment_status': 'paid' if user.get('is_paid', False) else 'unpaid'
        }), 200

    except Exception as e:
        print("❌ Token verification failed:", str(e))
        return jsonify({'success': False, 'error': 'Token invalid or expired'}), 401


# === ✅ Basic health check route ===
@app.route('/')
def home():
    return 'PIXIT backend running ✅'


@app.route('/api/diagnostics', methods=['GET'])
def run_diagnostics():
    global detected_issues
    detected_issues = []
    results = {}
    
    # CPU check
    cpu_usage = psutil.cpu_percent(interval=1)
    results["cpu"] = {"usage": cpu_usage}
    if cpu_usage > 80:
        detected_issues.append({"name": "High CPU usage detected", "type": "high_cpu"})
    
    # Memory check
    memory = psutil.virtual_memory()
    results["memory"] = {"total": memory.total, "used": memory.used, "percent": memory.percent}
    if memory.percent > 80:
        detected_issues.append({"name": "High memory usage detected", "type": "high_memory"})
    
    # Disk check
    disk = psutil.disk_usage('/')
    results["disk"] = {"total": disk.total, "used": disk.used, "percent": disk.percent}
    if disk.percent > 90:
        detected_issues.append({"name": "Low disk space", "type": "low_disk"})
    
    # Check temp directories
    temp_dirs = []
    if os.environ.get('TEMP'):
        temp_dirs.append(os.environ.get('TEMP'))
    if os.environ.get('TMP'):
        temp_dirs.append(os.environ.get('TMP'))
    
    total_temp_size = 0
    total_temp_files = 0
    
    for temp_dir in temp_dirs:
        try:
            for root, dirs, files in os.walk(temp_dir):
                for file in files:
                    try:
                        file_path = os.path.join(root, file)
                        total_temp_size += os.path.getsize(file_path)
                        total_temp_files += 1
                    except:
                        pass
        except:
            pass
    
    temp_size_mb = total_temp_size / (1024 * 1024)
    results["temp_files"] = {"count": total_temp_files, "size_mb": temp_size_mb}
    
    if temp_size_mb > 500:
        detected_issues.append({"name": "Large amount of temporary files", "type": "temp_files"})
    
    # Network check
    try:
        socket.create_connection(("8.8.8.8", 53), timeout=3)
        results["network"] = {"status": "connected"}
    except:
        results["network"] = {"status": "disconnected"}
        detected_issues.append({"name": "Internet connection issues", "type": "network"})
    
    # Browser cache check
    browser_cache_size = estimate_browser_cache_size()
    results["browser_cache"] = {"size_mb": browser_cache_size}
    
    if browser_cache_size > 200:
        detected_issues.append({"name": "Large browser cache", "type": "browser_cache"})
    
    # Windows services check (simplified for web version)
    has_service_issues = check_windows_services()
    results["services"] = {"optimizable": has_service_issues}
    
    if has_service_issues:
        detected_issues.append({"name": "Non-optimal Windows services", "type": "services"})
    
    # Return full results and detected issues
    return jsonify({
        "results": results,
        "issues": detected_issues,
        "issue_count": len(detected_issues)
    })

@app.route('/api/fix', methods=['POST'])
def fix_issues():
    global detected_issues
    
    request_data = request.get_json()
    issues_to_fix = request_data.get('issues', detected_issues)
    
    fixes_applied = []
    
    for issue in issues_to_fix:
        issue_type = issue.get('type')
        
        if issue_type == "temp_files" or issue_type == "low_disk":
            result = clean_temp_files()
            fixes_applied.append({"type": issue_type, "result": result})
            
        elif issue_type == "browser_cache":
            result = clear_browser_cache()
            fixes_applied.append({"type": issue_type, "result": result})
            
        elif issue_type == "network":
            result = reset_network()
            fixes_applied.append({"type": issue_type, "result": result})
            
        elif issue_type == "services":
            result = optimize_services()
            fixes_applied.append({"type": issue_type, "result": result})
            
        elif issue_type == "high_cpu" or issue_type == "high_memory":
            result = optimize_performance()
            fixes_applied.append({"type": issue_type, "result": result})
    
    # Final cleanup
    flush_dns()
    
    # Clear the detected issues after fixing
    detected_issues = []
    
    return jsonify({
        "success": True,
        "fixes_applied": fixes_applied
    })

@app.route('/api/schedule', methods=['POST'])
def set_schedule():
    global scheduled_tasks
    
    data = request.get_json()
    day = data.get('day', 'Sunday')
    hour = data.get('hour', '12')
    minute = data.get('minute', '00')
    
    # Map day names to abbreviations
    day_map = {
        "Sunday": "SUN",
        "Monday": "MON",
        "Tuesday": "TUE",
        "Wednesday": "WED",
        "Thursday": "THU",
        "Friday": "FRI",
        "Saturday": "SAT"
    }
    
    day_abbr = day_map.get(day, "SUN")
    
    # Format time
    time_str = f"{hour.zfill(2)}:{minute.zfill(2)}"
    
    # For web version, we'll just store the schedule (actual scheduling would require a background job)
    schedule_info = {
        "day": day,
        "time": time_str,
        "created_at": datetime.now().isoformat()
    }
    
    scheduled_tasks.append(schedule_info)
    
    # In a production environment, you would set up an actual cron job or Windows task
    # For demo purposes, we'll just return the schedule information
    
    return jsonify({
        "success": True,
        "schedule": schedule_info,
        "message": f"Scheduled weekly optimization for {day} at {time_str}"
    })

@app.route('/api/schedules', methods=['GET'])
def get_schedules():
    global scheduled_tasks
    return jsonify({
        "schedules": scheduled_tasks
    })

# Helper functions (similar to the original desktop app)
def clean_temp_files():
    # List of temp directories to clean
    temp_dirs = []
    if os.environ.get('TEMP'):
        temp_dirs.append(os.environ.get('TEMP'))
    if os.environ.get('TMP'):
        temp_dirs.append(os.environ.get('TMP'))
    
    # Add Windows Temp if exists
    win_temp = 'C:\\Windows\\Temp'
    if os.path.exists(win_temp):
        temp_dirs.append(win_temp)
        
    # Add Prefetch folder
    prefetch = 'C:\\Windows\\Prefetch'
    if os.path.exists(prefetch):
        temp_dirs.append(prefetch)
    
    files_removed = 0
    size_freed = 0
    
    # Clean each directory
    for temp_dir in temp_dirs:
        try:
            for item in os.listdir(temp_dir):
                item_path = os.path.join(temp_dir, item)
                try:
                    if os.path.isfile(item_path):
                        # Get file size before removing
                        try:
                            size_freed += os.path.getsize(item_path)
                        except:
                            pass
                        
                        os.unlink(item_path)
                        files_removed += 1
                    elif os.path.isdir(item_path):
                        shutil.rmtree(item_path, ignore_errors=True)
                        files_removed += 1
                except:
                    # Skip files that can't be removed
                    continue
        except:
            # Skip directories we can't access
            continue
    
    # Return results
    size_mb = size_freed / (1024 * 1024)
    return {
        "files_removed": files_removed,
        "size_freed_mb": round(size_mb, 2)
    }

def clear_browser_cache():
    # Chrome cache
    chrome_cache = os.path.expanduser("~\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cache")
    edge_cache = os.path.expanduser("~\\AppData\\Local\\Microsoft\\Edge\\User Data\\Default\\Cache")
    firefox_cache = os.path.expanduser("~\\AppData\\Local\\Mozilla\\Firefox\\Profiles")
    
    browsers_cleared = 0
    
    # Clear Chrome cache
    if os.path.exists(chrome_cache):
        try:
            shutil.rmtree(chrome_cache, ignore_errors=True)
            browsers_cleared += 1
        except:
            pass
        
    # Clear Edge cache
    if os.path.exists(edge_cache):
        try:
            shutil.rmtree(edge_cache, ignore_errors=True)
            browsers_cleared += 1
        except:
            pass
            
    # Clear Firefox cache (need to find profile directories)
    if os.path.exists(firefox_cache):
        try:
            for profile in os.listdir(firefox_cache):
                profile_cache = os.path.join(firefox_cache, profile, "cache2")
                if os.path.exists(profile_cache):
                    shutil.rmtree(profile_cache, ignore_errors=True)
            browsers_cleared += 1
        except:
            pass
    
    return {
        "browsers_cleared": browsers_cleared
    }

def flush_dns():
    try:
        subprocess.run("ipconfig /flushdns", shell=True, capture_output=True)
        return {"success": True}
    except:
        return {"success": False}

def reset_network():
    try:
        # Release IP
        subprocess.run("ipconfig /release", shell=True, capture_output=True)
        
        # Short delay
        time.sleep(2)
        
        # Renew IP
        subprocess.run("ipconfig /renew", shell=True, capture_output=True)
        
        return {"success": True}
    except:
        return {"success": False}

def optimize_services():
    # Check if admin
    try:
        is_admin = os.getuid() == 0
    except AttributeError:
        import ctypes
        is_admin = ctypes.windll.shell32.IsUserAnAdmin() != 0
    
    if not is_admin:
        return {"success": False, "reason": "Administrator privileges required"}
    
    # List of services that can be safely set to manual start
    services_to_optimize = [
        "SysMain",           # Superfetch
        "DiagTrack",         # Connected User Experiences and Telemetry
        "WSearch",           # Windows Search
        "wuauserv",          # Windows Update
        "PrintNotify"        # Printer notifications
    ]
    
    optimized = 0
    
    for service in services_to_optimize:
        try:
            # Check if service exists and is running
            check_cmd = f"sc query {service}"
            result = subprocess.run(check_cmd, shell=True, capture_output=True, text=True)
            
            if "RUNNING" in result.stdout:
                # Stop the service
                stop_cmd = f"net stop {service}"
                subprocess.run(stop_cmd, shell=True, capture_output=True)
                
                # Set to manual start
                config_cmd = f"sc config {service} start= demand"
                subprocess.run(config_cmd, shell=True, capture_output=True)
                
                optimized += 1
        except:
            continue
    
    return {
        "services_optimized": optimized
    }

def optimize_performance():
    # Kill unnecessary background processes
    processes_to_check = ["OneDrive.exe", "Teams.exe", "Skype.exe", "Dropbox.exe", "Steam.exe"]
    killed = 0
    
    for proc in psutil.process_iter(['pid', 'name']):
        try:
            for process_name in processes_to_check:
                if process_name.lower() in proc.info['name'].lower():
                    try:
                        process = psutil.Process(proc.info['pid'])
                        process.terminate()
                        killed += 1
                    except:
                        pass
        except:
            continue
    
    # Clear system working set
    try:
        # This command reduces RAM usage of running processes
        subprocess.run("powershell -Command \"[System.GC]::Collect()\"", shell=True)
    except:
        pass
        
    return {
        "processes_stopped": killed,
        "memory_optimized": True
    }

def estimate_browser_cache_size():
    total_cache_size = 0
    
    # Check common browser cache locations
    cache_locations = [
        os.path.expanduser("~\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cache"),
        os.path.expanduser("~\\AppData\\Local\\Microsoft\\Edge\\User Data\\Default\\Cache"),
        os.path.expanduser("~\\AppData\\Local\\Mozilla\\Firefox\\Profiles")
    ]
    
    for location in cache_locations:
        if os.path.exists(location):
            try:
                dir_size = 0
                # Only go one level deep to be quick
                for entry in os.scandir(location):
                    try:
                        if entry.is_file():
                            dir_size += entry.stat().st_size
                        elif entry.is_dir():
                            # For Firefox's multiple profiles
                            if "firefox" in location.lower():
                                cache_dir = os.path.join(entry.path, "cache2")
                                if os.path.exists(cache_dir):
                                    for cache_entry in os.scandir(cache_dir):
                                        if cache_entry.is_file():
                                            dir_size += cache_entry.stat().st_size
                            else:
                                # Just add a rough estimate for subdirectories
                                dir_size += 500000  # 500KB approximation
                    except:
                        continue
                
                total_cache_size += dir_size
            except:
                continue
    
    # Convert to MB
    return round(total_cache_size / (1024 * 1024), 2)

def check_windows_services():
    # Quick check for non-optimal services
    # Returns True if there are services to optimize
    services_to_check = ["SysMain", "DiagTrack", "WSearch"]
    
    for service in services_to_check:
        try:
            check_cmd = f"sc query {service}"
            result = subprocess.run(check_cmd, shell=True, capture_output=True, text=True)
            
            if "RUNNING" in result.stdout:
                return True
        except:
            continue
            
    return False

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=int(os.getenv("PORT", 5006)))
