import subprocess
import threading
import time
from datetime import datetime
import os
import easygui
from pymediainfo import MediaInfo
import pandas as pd

# Define the RTSP stream URL and output file
rtsp_url = 'rtsp://root:AxiSqsad4!@192.168.0.90/axis-media/media.amp?resolution=1920x1080'
duration = 60  # Time in seconds


def record_rtsp_stream(rtsp_url, output_file, duration, title):
    """
    Records a specified duration of video from an RTSP stream.

    Parameters:
    rtsp_url (str): The RTSP URL of the camera stream.
    output_file (str): The file path where the video will be saved.
    duration (int): The duration in seconds for which to record the video.
    title (str): The title metadata for the video.
    """

    # Function to run the FFmpeg command
    def run_ffmpeg():
        subprocess.run([
            r'C:\ffmpeg\bin\ffmpeg.exe',
            '-rtsp_transport', 'tcp',
            '-i', rtsp_url,
            '-c:v', 'libx264',
            #'-ss', '00:00:05',  # Skip the first second to avoid initial freezing
            '-preset', 'veryfast',
            '-t', str(duration),
            '-metadata', f'title={title}',
            '-r', '60',
            '-fps_mode', 'cfr',
            '-flags', '+global_header',
            output_file
        ])

    # Start the FFmpeg recording in a separate thread
    ffmpeg_thread = threading.Thread(target=run_ffmpeg)
    ffmpeg_thread.start()
    ffmpeg_thread.join()

    print(f"\nVideo recording complete and saved as '{output_file}'")

# Create a folder named "videos" if it doesn't exist
output_folder = 'videos'
os.makedirs(output_folder, exist_ok=True)

# Generate a unique output file name based on the current date and time
output_file = os.path.join("videos", datetime.now().strftime("%Y%m%d_%H%M%S.mp4"))

# Use the current date and time as the title metadata
title = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# Record the video stream
record_rtsp_stream(rtsp_url, output_file, duration, title)


# Check if the existing DataFrame CSV file exists
existing_df_csv = 'videos/video_metadata.csv'
if os.path.exists(existing_df_csv):
    # Load existing DataFrame from CSV
    existing_df = pd.read_csv(existing_df_csv)
else:
    existing_df = None

# Extract metadata from video stream
media_info = MediaInfo.parse(output_file)

metadata = {
    'file_name': "N/A",
    "timestamp": os.path.join(title),
    "file_size_KB": "N/A",
    "overall_bit_rate_bps": "N/A",
    "video_codec": "N/A",
    "width": "N/A",
    "height": "N/A",
    "fps": "N/A",
    "duration_ms": "N/A",
    "description": "N/A"
}

metadata_list = []

for track in media_info.tracks:
    if track.track_type == 'General':
        metadata["file_name"] = track.file_name_extension
        metadata["file_size_KB"] = track.file_size/1024
        metadata["overall_bit_rate_bps"] = track.overall_bit_rate
    elif track.track_type == 'Video':
        metadata["video_codec"] = track.internet_media_type
        metadata["width"] = track.width
        metadata["height"] = track.height
        metadata["fps"] = track.frame_rate
        metadata["duration_ms"] = track.duration


metadata["description"] = easygui.enterbox("Enter a description for the video:")

metadata_list.append(metadata)

# Create a DataFrame from the metadata list
if metadata_list:
    new_df = pd.DataFrame(metadata_list)

    # Concatenate new DataFrame with existing DataFrame (if it exists)
    if existing_df is not None:
        df = pd.concat([existing_df, new_df], ignore_index=True)
    else:
        df = new_df

    # Save the DataFrame to a CSV file
    df.to_csv(existing_df_csv, index=False)