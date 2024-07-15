import cv2
import os

def extract_first_frame_from_videos(videos_folder, images_folder):

    # Ensure the images_folder exists
    if not os.path.exists(images_folder):
        os.makedirs(images_folder)

    # Get a list of all files in the videos folder
    video_files = [f for f in os.listdir(videos_folder) if os.path.isfile(os.path.join(videos_folder, f))]

    for video_file in video_files:
        video_path = os.path.join(videos_folder, video_file)

        # Open the video file
        video_capture = cv2.VideoCapture(video_path)

        # Read the first frame
        success, frame = video_capture.read()

        if success:
            # Construct the output image path
            image_name = os.path.splitext(video_file)[0] + '.jpg'
            image_path = os.path.join(images_folder, image_name)

            # Save the frame as a JPEG image
            cv2.imwrite(image_path, frame)

        # Release the video capture object
        video_capture.release()



# Define the folders
videos_folder = r'C:\Users\axt5780\Documents\Fikris_experiments'
images_folder = r'C:\Users\axt5780\Documents\Fikris_experiments\Frames'

# Call the function
extract_first_frame_from_videos(videos_folder, images_folder)

