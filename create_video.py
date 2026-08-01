import subprocess
import threading
from datetime import datetime
import os, sys
import easygui
from pymediainfo import MediaInfo
import pandas as pd

# Camera configurations
CAMERAS = [
    {
        "name": "AXIS-1375E",
        "rtsp_url": "rtsp://root:AxiSqsad4!@192.168.13.102/axis-media/media.amp?resolution=1920x1080",
    },
    {
        "name": "VivoTek-IT-9380-H-36mm",
        "rtsp_url": "rtsp://root:2640Padlock!@192.168.13.100:554/live1s1.sdp",
    },
]

DURATION = 15  # Time in seconds


def record_rtsp_stream(rtsp_url, output_file, duration, title):
    """
    Records a specified duration of video from an RTSP stream.
    Returns True on success, False on failure.
    """
    ffmpeg_path = os.environ.get('FFMPEG-IVyTools', 'ffmpeg')
    try:
        result = subprocess.run([
            ffmpeg_path,
            '-rtsp_transport', 'tcp',
            '-i', rtsp_url,
            '-c:v', 'libx264',
            '-preset', 'veryfast',
            '-t', str(duration),
            '-metadata', f'title={title}',
            '-r', '60',
            '-fps_mode', 'cfr',
            '-flags', '+global_header',
            output_file
        ], capture_output=True, text=True)
        if result.returncode != 0:
            print(f"  ERROR recording {output_file}: {result.stderr[-200:]}")
            return False
        return True
    except FileNotFoundError:
        print(f"  ERROR: ffmpeg not found. Set FFMPEG-IVyTools env variable or add ffmpeg to PATH.")
        return False


def record_cameras_concurrently(cameras, duration, output_folder):
    """
    Launch all camera recordings simultaneously and wait for all to finish.
    Returns list of (camera_config, output_file, success) tuples.
    """
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    title = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    results = []
    threads = []

    def _record(cam, out_file):
        success = record_rtsp_stream(cam["rtsp_url"], out_file, duration, title)
        results.append((cam, out_file, success))

    for cam in cameras:
        output_file = os.path.join(output_folder, f"{timestamp_str}_{cam['name']}.mp4")
        t = threading.Thread(target=_record, args=(cam, output_file))
        threads.append(t)

    # Start all threads simultaneously
    for t in threads:
        t.start()

    # Wait for all to complete
    for t in threads:
        t.join()

    return results, title


def extract_video_metadata(output_file, title):
    """Extract metadata from a recorded video file."""
    media_info = MediaInfo.parse(output_file)

    metadata = {
        'file_name': "N/A",
        "timestamp": title,
        "file_size_KB": "N/A",
        "overall_bit_rate_bps": "N/A",
        "video_codec": "N/A",
        "width": "N/A",
        "height": "N/A",
        "fps": "N/A",
        "duration_ms": "N/A",
        "description": "N/A",
    }

    for track in media_info.tracks:
        if track.track_type == 'General':
            metadata["file_name"] = track.file_name_extension
            metadata["file_size_KB"] = track.file_size / 1024
            metadata["overall_bit_rate_bps"] = track.overall_bit_rate
        elif track.track_type == 'Video':
            metadata["video_codec"] = track.internet_media_type
            metadata["width"] = track.width
            metadata["height"] = track.height
            metadata["fps"] = track.frame_rate
            metadata["duration_ms"] = track.duration

    return metadata


def collect_user_metadata(metadata, existing_df, cam_name):
    """Prompt the user for additional metadata about the recording."""
    gui_title = f"Video info — {cam_name}: {metadata.get('file_name', '')}"

    same_angle = easygui.ynbox('Same camera position as last time?', gui_title, ('Yes', 'No'))
    if same_angle is False:
        msg = "Type rotation values"
        fieldNames = ["Pitch", "Yaw"]
        fieldValues = easygui.multenterbox(msg, gui_title, fieldNames)
        if fieldValues is None:
            sys.exit(0)
        while True:
            errmsg = ""
            for i, name in enumerate(fieldNames):
                if fieldValues[i].strip() == "":
                    errmsg += f"{name} is a required field.\n\n"
            if errmsg == "":
                break
            fieldValues = easygui.multenterbox(errmsg, gui_title, fieldNames, fieldValues)
            if fieldValues is None:
                break
        metadata["Pitch"] = fieldValues[0]
        metadata["Yaw"] = fieldValues[1]
    else:
        if existing_df is not None and "Pitch" in existing_df.columns:
            metadata["Pitch"] = existing_df["Pitch"].iloc[-1]
            metadata["Yaw"] = existing_df["Yaw"].iloc[-1]
        else:
            metadata["Pitch"] = "N/A"
            metadata["Yaw"] = "N/A"

    extra_light = easygui.ynbox('Is there added light?', gui_title, ('Yes', 'No'))
    metadata["Light"] = extra_light
    if extra_light is True:
        msg = "Type angle in relation to camera"
        fieldNames = ["Light angle"]
        fieldValues = easygui.multenterbox(msg, gui_title, fieldNames)
        if fieldValues is None:
            sys.exit(0)
        while True:
            errmsg = ""
            for i, name in enumerate(fieldNames):
                if fieldValues[i].strip() == "":
                    errmsg += f"{name} is a required field.\n\n"
            if errmsg == "":
                break
            fieldValues = easygui.multenterbox(errmsg, gui_title, fieldNames, fieldValues)
            if fieldValues is None:
                break
        metadata["Light angle"] = fieldValues[0]

    added_seeding = easygui.ynbox('Is there seeding?', gui_title, ('Yes', 'No'))
    metadata["Seeding"] = added_seeding

    metadata["description"] = easygui.enterbox("Enter a description for the video:", gui_title)

    return metadata


def main():
    # Create output folder
    output_folder = 'videos'
    os.makedirs(output_folder, exist_ok=True)

    # Let user pick which cameras to record
    cam_names = [cam["name"] for cam in CAMERAS]
    choices = easygui.multchoicebox(
        "Select cameras to record from:",
        "Camera Selection",
        cam_names,
    )
    if not choices:
        print("No cameras selected. Exiting.")
        sys.exit(0)

    selected_cameras = [cam for cam in CAMERAS if cam["name"] in choices]

    print(f"Recording {len(selected_cameras)} camera(s) concurrently for {DURATION}s...")

    # Record all selected cameras at the same time
    results, title = record_cameras_concurrently(selected_cameras, DURATION, output_folder)

    # Process results
    successful = [(cam, path) for cam, path, success in results if success]
    failed = [(cam, path) for cam, path, success in results if not success]

    for cam, path in failed:
        print(f"  FAILED: {cam['name']} — no video file produced.")

    if not successful:
        print("No recordings succeeded. Exiting.")
        sys.exit(1)

    # Load existing metadata CSV
    existing_df_csv = os.path.join(output_folder, 'video_metadata.csv')
    if os.path.exists(existing_df_csv):
        existing_df = pd.read_csv(existing_df_csv)
    else:
        existing_df = None

    metadata_list = []

    for cam, output_file in successful:
        print(f"\n  Video recording complete: {output_file} ({cam['name']})")

        metadata = extract_video_metadata(output_file, title)
        metadata["camera"] = cam["name"]
        metadata = collect_user_metadata(metadata, existing_df, cam["name"])
        metadata_list.append(metadata)

    # Save metadata
    if metadata_list:
        new_df = pd.DataFrame(metadata_list)
        if existing_df is not None:
            df = pd.concat([existing_df, new_df], ignore_index=True)
        else:
            df = new_df
        df.to_csv(existing_df_csv, index=False)
        print(f"\nMetadata saved to {existing_df_csv}")


if __name__ == "__main__":
    main()
