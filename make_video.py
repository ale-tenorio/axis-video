import cv2
import os


def add_timer_to_frame(frame, counter):
    # Define the position and font for the timer
    position = (frame.shape[1] - 150, 50)
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 1
    font_color = (255, 255, 255)  # white color
    thickness = 2

    # Format the counter as a time string (mm:ss)
    minutes = counter // 60
    seconds = counter % 60
    time_text = f'{minutes:02}:{seconds:02}'

    # Add the timer text to the frame
    cv2.putText(frame, time_text, position, font, font_scale, font_color, thickness, cv2.LINE_AA)

    return frame


def create_video_from_images(images_folder, output_video_path, frame_rate):
    # Get a list of all image files in the folder, sorted by name
    image_files = sorted([f for f in os.listdir(images_folder) if os.path.isfile(os.path.join(images_folder, f))])

    # Check if there are any images
    if not image_files:
        raise ValueError("No images found in the specified folder")

    # Read the first image to determine the size
    first_image_path = os.path.join(images_folder, image_files[0])
    first_image = cv2.imread(first_image_path)

    if first_image is None:
        raise ValueError(f"Could not read the first image at path: {first_image_path}")

    height, width, layers = first_image.shape

    # Define the codec and create VideoWriter object
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    video_writer = cv2.VideoWriter(output_video_path, fourcc, frame_rate, (width, height))

    counter = 0
    increment = 15  # 15 seconds increment

    for image_file in image_files:
        image_path = os.path.join(images_folder, image_file)
        frame = cv2.imread(image_path)

        if frame is None:
            print(f"Warning: Could not read image at path: {image_path}")
            continue

        # Add timer to frame
        frame_with_timer = add_timer_to_frame(frame, counter)
        video_writer.write(frame_with_timer)

        counter += increment

    # Release the video writer object
    video_writer.release()
    print(f"Video saved successfully at: {output_video_path}")


# Define the folders and parameters
images_folder = r'C:\Users\axt5780\Documents\Fikris_experiments\Frames'
output_video_path = r'C:\Users\axt5780\Documents\Fikris_experiments\Frames\video.mp4'
frame_rate = 4  # desired frame rate (1 frame per second)

# Create video from images
create_video_from_images(images_folder, output_video_path, frame_rate)
