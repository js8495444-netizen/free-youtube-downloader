#!/usr/bin/env python3
import os
import tempfile
import time
import uuid
import glob
import re
import threading
import shutil
from flask import Flask, request, send_file, jsonify
from flask_cors import CORS
from yt_dlp import YoutubeDL
from collections import defaultdict
from datetime import datetime, timedelta

app = Flask(__name__)
# Allow Netlify frontend in production
if os.environ.get('FLASK_ENV') == 'production':
    CORS(app, origins=["https://nmc-free-youtube-video-downloader.netlify.app", "https://your-replit-app.replit.app"])
else:
    CORS(app)  # Development ke liye sab allow

# Thread-safe progress storage - har request ka apna unique ID
# Format: {request_id: {'current': 0, 'total': 0, 'speed': 0, 'status': 'idle'}}
progress_storage = defaultdict(dict)
progress_lock = threading.Lock()

# Rate limiting - IP address based (simple implementation)
rate_limit = defaultdict(list)
rate_limit_lock = threading.Lock()
MAX_REQUESTS_PER_MINUTE = 10  # Ek minute mein max 10 requests

# Using temporary directory instead of permanent storage
TEMP_DIR = tempfile.gettempdir()

# Active downloads count (to prevent overload)
active_downloads = 0
downloads_lock = threading.Lock()
MAX_CONCURRENT_DOWNLOADS = 50  # Maximum 50 simultaneous downloads

def cleanup_old_temp_files():
    """Clean up any old temp video files from previous downloads"""
    try:
        pattern = os.path.join(TEMP_DIR, 'yt_dlp_temp_*.mp4')
        old_files = glob.glob(pattern)
        for old_file in old_files:
            try:
                # Delete files older than 5 minutes (safer for concurrent downloads)
                if os.path.exists(old_file):
                    file_age = time.time() - os.path.getmtime(old_file)
                    if file_age > 300:  # 5 minutes
                        os.remove(old_file)
            except:
                pass
    except:
        pass

def check_rate_limit(ip_address):
    """Check if IP address has exceeded rate limit"""
    with rate_limit_lock:
        now = datetime.now()
        # Remove old entries (older than 1 minute)
        rate_limit[ip_address] = [
            req_time for req_time in rate_limit[ip_address]
            if now - req_time < timedelta(minutes=1)
        ]
        
        # Check if limit exceeded
        if len(rate_limit[ip_address]) >= MAX_REQUESTS_PER_MINUTE:
            return False
        
        # Add current request
        rate_limit[ip_address].append(now)
        return True

def cleanup_old_progress():
    """Remove old progress entries (older than 10 minutes)"""
    with progress_lock:
        now = time.time()
        to_remove = []
        for req_id, data in progress_storage.items():
            if 'timestamp' in data and now - data['timestamp'] > 600:  # 10 minutes
                to_remove.append(req_id)
        for req_id in to_remove:
            del progress_storage[req_id]

def check_ffmpeg_available():
    """Check if ffmpeg is available in the system"""
    return shutil.which('ffmpeg') is not None

def format_size(size_bytes):
    """Convert bytes to human readable format"""
    if not size_bytes:
        return "Unknown"
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} TB"

def format_duration(seconds):
    """Convert seconds to MM:SS or HH:MM:SS format"""
    if not seconds:
        return "Unknown"
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"

@app.route("/api/info", methods=["POST"])
def get_video_info():
    """Extract video information and available formats"""
    data = request.get_json()
    if not data or not data.get("url"):
        return jsonify({"error": "URL bhejo pehle"}), 400
    
    url = data["url"]
    
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': False,
    }
    
    try:
        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
            # Extract video details
            title = info.get('title', 'Unknown Title')
            thumbnail = info.get('thumbnail', '')
            duration = info.get('duration', 0)
            
            # Get all available formats
            formats = info.get('formats', [])
            
            # Filter and organize formats
            video_formats = []
            seen_qualities = set()
            
            # First, try to find combined formats (video + audio)
            for fmt in formats:
                if fmt.get('vcodec') != 'none' and fmt.get('acodec') != 'none':
                    height = fmt.get('height')
                    ext = fmt.get('ext', 'mp4')
                    filesize = fmt.get('filesize') or fmt.get('filesize_approx', 0)
                    format_id = fmt.get('format_id', '')
                    
                    if height:
                        quality_label = f"{height}p"
                        quality_key = quality_label
                        
                        if quality_key not in seen_qualities:
                            seen_qualities.add(quality_key)
                            video_formats.append({
                                'quality': quality_label,
                                'ext': ext,
                                'filesize': format_size(filesize),
                                'format_id': format_id,
                                'height': height
                            })
                        elif ext == 'mp4':
                            # Replace with mp4 if available
                            for i, vf in enumerate(video_formats):
                                if vf['quality'] == quality_label:
                                    video_formats[i] = {
                                        'quality': quality_label,
                                        'ext': ext,
                                        'filesize': format_size(filesize),
                                        'format_id': format_id,
                                        'height': height
                                    }
                                    break
            
            # If no combined formats, create format strings for video+audio merging
            if not video_formats:
                # Get unique video heights
                video_heights = {}
                best_audio_id = None
                best_audio_bitrate = 0
                
                for fmt in formats:
                    height = fmt.get('height')
                    if height and fmt.get('vcodec') != 'none' and fmt.get('acodec') == 'none':
                        if height not in video_heights:
                            video_heights[height] = fmt.get('format_id', '')
                    elif fmt.get('acodec') != 'none' and fmt.get('vcodec') == 'none':
                        # Find best audio format
                        audio_bitrate = fmt.get('abr', 0) or fmt.get('tbr', 0) or 0
                        if audio_bitrate > best_audio_bitrate:
                            best_audio_bitrate = audio_bitrate
                            best_audio_id = fmt.get('format_id', '')
                
                # Use bestaudio if no specific audio format found
                if not best_audio_id:
                    best_audio_id = 'bestaudio'
                
                # Create format combinations
                for height in sorted(video_heights.keys(), reverse=True):
                    video_id = video_heights[height]
                    format_id = f"{video_id}+{best_audio_id}"
                    
                    # Estimate file size (rough)
                    total_size = 0
                    for fmt in formats:
                        if fmt.get('format_id') == video_id or fmt.get('format_id') == best_audio_id:
                            total_size += fmt.get('filesize') or fmt.get('filesize_approx', 0)
                    
                    video_formats.append({
                        'quality': f"{height}p",
                        'ext': 'mp4',
                        'filesize': format_size(total_size) if total_size else "Unknown",
                        'format_id': format_id,
                        'height': height
                    })
            
            # Sort by height (quality) descending
            video_formats.sort(key=lambda x: x['height'], reverse=True)
            
            # Fallback if still no formats
            if not video_formats:
                video_formats.append({
                    'quality': 'Best',
                    'ext': 'mp4',
                    'filesize': 'Unknown',
                    'format_id': 'best',
                    'height': 999
                })
            
            # Get audio-only formats
            audio_formats = []
            audio_seen = set()
            ffmpeg_available = check_ffmpeg_available()
            
            for fmt in formats:
                if fmt.get('acodec') != 'none' and fmt.get('vcodec') == 'none':
                    abr = fmt.get('abr', 0) or fmt.get('tbr', 0) or 0
                    filesize = fmt.get('filesize') or fmt.get('filesize_approx', 0)
                    format_id = fmt.get('format_id', '')
                    ext = fmt.get('ext', 'm4a')
                    
                    # Create quality label based on bitrate
                    if abr >= 192:
                        quality_label = "Audio (High Quality)"
                    elif abr >= 128:
                        quality_label = "Audio (Medium Quality)"
                    else:
                        quality_label = "Audio (Standard)"
                    
                    # Avoid duplicates
                    if quality_label not in audio_seen:
                        audio_seen.add(quality_label)
                        audio_formats.append({
                            'quality': quality_label,
                            'ext': ext if not ffmpeg_available else 'mp3',
                            'filesize': format_size(filesize),
                            'format_id': format_id,
                            'height': 0,  # Audio has no height
                            'type': 'audio'
                        })
            
            # Add bestaudio option if we have audio formats
            if audio_formats or True:  # Always show audio option
                # Add a general "Audio" option
                audio_ext = 'mp3' if ffmpeg_available else 'm4a'
                audio_formats.insert(0, {
                    'quality': f'Audio Only ({audio_ext.upper()})',
                    'ext': audio_ext,
                    'filesize': 'Unknown',
                    'format_id': 'bestaudio',
                    'height': 0,
                    'type': 'audio'
                })
            
            # Combine video and audio formats
            all_formats = video_formats + audio_formats
            
            return jsonify({
                'title': title,
                'thumbnail': thumbnail,
                'duration': duration,
                'duration_formatted': format_duration(duration),
                'formats': all_formats
            })
            
    except Exception as e:
        return jsonify({"error": f"Error extracting video info: {str(e)}"}), 500

@app.route("/api/download", methods=["POST"])
def download_video():
    global active_downloads
    
    # Rate limiting check
    client_ip = request.remote_addr or 'unknown'
    if not check_rate_limit(client_ip):
        return jsonify({"error": "Too many requests. Please wait a moment."}), 429
    
    # Check concurrent downloads limit
    with downloads_lock:
        if active_downloads >= MAX_CONCURRENT_DOWNLOADS:
            return jsonify({"error": "Server is busy. Please try again in a moment."}), 503
        active_downloads += 1
    
    # Generate unique request ID for this download
    request_id = str(uuid.uuid4())
    
    # Initialize progress for this request
    with progress_lock:
        progress_storage[request_id] = {
            'current': 0,
            'total': 0,
            'speed': 0,
            'status': 'downloading',
            'timestamp': time.time()
        }
    
    try:
        data = request.get_json()
        if not data or not data.get("url"):
            return jsonify({"error": "URL bhejo pehle"}), 400

        url = data["url"]
        quality = data.get("quality", None)  # e.g., "1080p", "720p", etc.
        format_id = data.get("format_id", None)  # Specific format ID from yt-dlp
        video_title = data.get("title", None)  # Video title from frontend
        is_audio_only = data.get("is_audio", False)  # Check if audio-only download
        
        final_file = [None]  # mutable variable
        video_info_data = {}  # Store video info for filename
        
        # Clean up old temp files before starting new download
        cleanup_old_temp_files()
        cleanup_old_progress()

        def progress_hook(d):
            with progress_lock:
                if request_id in progress_storage:
                    if d['status'] == 'downloading':
                        progress_storage[request_id]['current'] = d.get('downloaded_bytes', 0)
                        progress_storage[request_id]['total'] = d.get('total_bytes', 0)
                        progress_storage[request_id]['speed'] = d.get('speed', 0)
                        progress_storage[request_id]['status'] = 'downloading'
                    elif d['status'] == 'finished':
                        progress_storage[request_id]['current'] = progress_storage[request_id]['total']
                        progress_storage[request_id]['status'] = 'finished'
                        final_file[0] = d['filename']

        # Create a UNIQUE temporary file for this download (timestamp + UUID)
        unique_id = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        
        # Build format selector based on quality
        if is_audio_only or (format_id and format_id == 'bestaudio'):
            # Audio-only download
            temp_file_path = os.path.join(TEMP_DIR, f'yt_dlp_temp_{unique_id}.%(ext)s')
            format_selector = 'bestaudio/best'
            
            # Check if ffmpeg is available for MP3 conversion
            if check_ffmpeg_available():
                output_format = 'mp3'
                postprocessors = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
            else:
                # If ffmpeg not available, try to get audio in m4a format (no conversion needed)
                format_selector = 'bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best'
                output_format = 'm4a'  # Will be changed to actual extension
                postprocessors = []
        elif format_id and format_id != 'best' and format_id != 'bestaudio':
            # Use specific format ID if provided (yt-dlp handles merging automatically)
            temp_file_path = os.path.join(TEMP_DIR, f'yt_dlp_temp_{unique_id}.%(ext)s')
            format_selector = format_id
            output_format = 'mp4'
            postprocessors = []
        elif quality:
            # Extract height from quality string (e.g., "1080p" -> 1080)
            temp_file_path = os.path.join(TEMP_DIR, f'yt_dlp_temp_{unique_id}.%(ext)s')
            height_match = re.search(r'(\d+)', quality)
            if height_match:
                height = int(height_match.group(1))
                # Try to get exact height with audio merge
                format_selector = f'bestvideo[height<={height}]+bestaudio/best[height<={height}][ext=mp4]/best[height<={height}]/best'
            else:
                format_selector = 'bestvideo+bestaudio/best[ext=mp4]/best'
            output_format = 'mp4'
            postprocessors = []
        else:
            # Default: best quality with audio
            temp_file_path = os.path.join(TEMP_DIR, f'yt_dlp_temp_{unique_id}.%(ext)s')
            format_selector = 'bestvideo+bestaudio/best[ext=mp4]/best'
            output_format = 'mp4'
            postprocessors = []
        
        ydl_opts = {
            'outtmpl': temp_file_path,
            'format': format_selector,
            'merge_output_format': output_format,
            'noplaylist': True,
            'progress_hooks': [progress_hook],
            'quiet': False,
            'no_warnings': False,
        }
        
        # Add postprocessors for audio conversion
        if postprocessors:
            ydl_opts['postprocessors'] = postprocessors

        with YoutubeDL(ydl_opts) as ydl:
            # Extract video info to get title if not provided
            if not video_title:
                try:
                    info = ydl.extract_info(url, download=False)
                    video_title = info.get('title', 'video')
                except:
                    video_title = 'video'
            
            ydl.download([url])

        if final_file[0] and os.path.exists(final_file[0]):
            # Sanitize video title for filename (remove invalid characters)
            def sanitize_filename(title):
                # Remove invalid characters for filenames
                invalid_chars = '<>:"/\\|?*'
                for char in invalid_chars:
                    title = title.replace(char, '')
                # Remove leading/trailing spaces and dots
                title = title.strip(' .')
                # Limit length to 200 characters
                if len(title) > 200:
                    title = title[:200]
                # Replace multiple spaces with single space
                title = ' '.join(title.split())
                return title if title else 'video'
            
            # Create filename with original title
            safe_title = sanitize_filename(video_title)
            
            # Determine file extension based on download type and actual file
            if is_audio_only or (format_id and format_id == 'bestaudio'):
                # Get actual file extension from downloaded file
                actual_ext = os.path.splitext(final_file[0])[1].lstrip('.')
                if actual_ext in ['mp3', 'm4a', 'webm', 'ogg']:
                    file_ext = actual_ext
                else:
                    file_ext = 'mp3'  # Default fallback
                
                # Set appropriate mimetype
                if file_ext == 'mp3':
                    mimetype = 'audio/mpeg'
                elif file_ext == 'm4a':
                    mimetype = 'audio/mp4'
                elif file_ext == 'webm':
                    mimetype = 'audio/webm'
                else:
                    mimetype = 'audio/mpeg'
            else:
                file_ext = 'mp4'
                mimetype = 'video/mp4'
            
            download_filename = f"{safe_title}.{file_ext}"
            
            # Send file directly - browser will handle download
            response = send_file(
                final_file[0],
                as_attachment=True,
                download_name=download_filename,
                mimetype=mimetype
            )
            
            # Clean up after sending the file (always try to delete)
            def cleanup_file():
                try:
                    if final_file[0] and os.path.exists(final_file[0]):
                        os.remove(final_file[0])
                except:
                    pass
            
            # Clean up in background (non-blocking)
            threading.Thread(target=cleanup_file, daemon=True).start()
            
            return response
        else:
            return jsonify({"error": "Download fail ho gaya, file nahi mili"}), 500

    except Exception as e:
        # Clean up on error too
        try:
            if final_file[0] and os.path.exists(final_file[0]):
                os.remove(final_file[0])
        except:
            pass
        return jsonify({"error": f"Error: {str(e)}"}), 500
    
    finally:
        # Decrement active downloads counter
        with downloads_lock:
            active_downloads = max(0, active_downloads - 1)
        
        # Clean up progress data after 1 minute
        def delayed_cleanup():
            time.sleep(60)
            with progress_lock:
                if request_id in progress_storage:
                    del progress_storage[request_id]
        
        threading.Thread(target=delayed_cleanup, daemon=True).start()

@app.route("/api/progress", methods=["GET"])
def get_progress():
    # Get request ID from query parameter (frontend will need to send this)
    request_id = request.args.get('request_id', None)
    
    if not request_id:
        return jsonify({"error": "Request ID required"}), 400
    
    with progress_lock:
        if request_id not in progress_storage:
            return jsonify({
                'percentage': 0,
                'speed': "0.00 MiB/s",
                'status': 'idle',
                'current': 0,
                'total': 0
            })
        
        progress_data = progress_storage[request_id]
    
    if progress_data.get('total', 0) > 0:
        percentage = (progress_data.get('current', 0) / progress_data['total']) * 100
    else:
        percentage = 0
    
    speed_mb = progress_data.get('speed', 0) / (1024 * 1024) if progress_data.get('speed', 0) > 0 else 0
    
    return jsonify({
        'percentage': round(percentage, 1),
        'speed': f"{speed_mb:.2f} MiB/s",
        'status': progress_data.get('status', 'idle'),
        'current': progress_data.get('current', 0),
        'total': progress_data.get('total', 0)
    })

@app.route("/api/health", methods=["GET"])
def health_check():
    """Health check endpoint for monitoring"""
    with downloads_lock:
        active = active_downloads
    return jsonify({
        'status': 'healthy',
        'active_downloads': active,
        'max_concurrent': MAX_CONCURRENT_DOWNLOADS,
        'timestamp': time.time()
    })

if __name__ == "__main__":
    # Production ke liye Replit use karo:
    # Replit automatically sets PORT and handles web serving
    # Development server (single-threaded, not for production)
    app.run(host="0.0.0.0", port=int(os.environ.get('PORT', 5000)), debug=False, threaded=True)