import subprocess
from datetime import datetime
import os, time

# Define the RTSP stream URL and output file
rtsp_url = 'rtsp://root:AxiSqsad4!@192.168.0.90/axis-media/media.amp?resolution=1920x1080'
duration = 10  # Record for 10 seconds
time_lag = 5*60 # Time between recordings

def record_rtsp_stream(rtsp_url, output_file, duration, title):
    """
    Records a specified duration of video from an RTSP stream.

    Parameters:
    rtsp_url (str): The RTSP URL of the camera stream.
    output_file (str): The file path where the video will be saved.
    duration (int): The duration in seconds for which to record the video.
    ffmpeg_path (str): The path to the FFmpeg executable.
    """
    # Use subprocess to call FFmpeg with the specified duration
    subprocess.run([
        r'C:\ffmpeg\bin\ffmpeg.exe',
        '-i', rtsp_url,
        '-c', 'copy',
        '-c:v', 'libx264',  # Encode video with H.264 codec
        '-t', str(duration),
        '-metadata', f'title={title}',  # Set the title metadata
        output_file
    ])

    print(f"Video recording complete and saved as '{output_file}'")

# Create a folder named "videos" if it doesn't exist
output_folder = 'timelapse'
os.makedirs(output_folder, exist_ok=True)

# Infinite loop to continuously record videos every 5 minutes
while True:
    # Generate a unique output file name based on the current date and time
    output_file = os.path.join("timelapse", datetime.now().strftime("%Y%m%d_%H%M%S.mp4"))

    # Use the current date and time as the title metadata
    title = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Record the video stream
    record_rtsp_stream(rtsp_url, output_file, duration, title)

    # Wait for 5 minutes before recording the next video
    time.sleep(time_lag - duration)  # 5 minutes minus duration to account for processing time
