# YouTube Video & Audio Downloader

A modern web application to download YouTube videos and audio with quality selection.

## Features

- 🎬 Download videos in multiple qualities (1080p, 720p, 480p, etc.)
- 🎵 Download audio only (MP3/M4A format)
- 📱 Responsive design with beautiful UI
- ⚡ Real-time download progress
- 🔄 Supports concurrent downloads (100+ users)
- 🎯 Quality selection dropdown
- 📝 Original YouTube title as filename

## Installation

### 1. Install Python Dependencies

```bash
pip install -r requirements.txt
```

### 2. Install FFmpeg (Optional but Recommended)

FFmpeg is required for **MP3 audio conversion**. Without it, audio downloads will be in M4A format.

#### Windows:
1. Download from [ffmpeg.org](https://ffmpeg.org/download.html)
2. Extract and add to PATH, OR
3. Use chocolatey: `choco install ffmpeg`

#### macOS:
```bash
brew install ffmpeg
```

#### Linux (Ubuntu/Debian):
```bash
sudo apt update
sudo apt install ffmpeg
```

#### Linux (CentOS/RHEL):
```bash
sudo yum install ffmpeg
```

### 3. Run the Application

**Development:**
```bash
python app.py
```

**Production (with Gunicorn):**
```bash
gunicorn -w 4 -b 0.0.0.0:5000 app:app --timeout 300
```

## Usage

1. Open `website/index.html` in your browser
2. Paste a YouTube URL
3. Click "Get Video" to see available formats
4. Select quality (Video or Audio)
5. Click "Download"

## Project Structure

```
screate/
├── app.py                 # Flask backend server
├── requirements.txt       # Python dependencies
├── website/
│   ├── index.html        # Frontend HTML
│   ├── script.js         # Frontend JavaScript
│   └── style.css         # Styling
└── README.md             # This file
```

## API Endpoints

- `POST /api/info` - Get video information and formats
- `POST /api/download` - Download video/audio
- `GET /api/progress` - Get download progress
- `GET /api/health` - Health check

## Notes

- **FFmpeg**: Required for MP3 conversion. Without it, audio downloads will be in native format (usually M4A).
- **Concurrent Downloads**: Supports up to 50 simultaneous downloads
- **Rate Limiting**: 10 requests per minute per IP address
- **File Cleanup**: Temporary files are automatically cleaned up

## Troubleshooting

### FFmpeg Not Found Error

If you see "ffprobe and ffmpeg not found":
- Install FFmpeg (see Installation section above)
- OR the app will automatically use M4A format (no conversion needed)

### Port Already in Use

Change the port in `app.py`:
```python
app.run(host="0.0.0.0", port=5001, debug=True)
```

## License

Free to use and modify.
