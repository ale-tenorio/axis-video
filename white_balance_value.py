import cv2
import numpy as np
import time
import csv
import os
from datetime import datetime


# Define the function to capture the ROI and calculate the average RGB color
def get_average_rgb_from_roi(frame, x, y, w, h):
    # Define the ROI based on the provided coordinates
    roi = frame[y:y + h, x:x + w]
    # Convert the ROI to RGB (OpenCV uses BGR by default)
    roi_rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
    # Calculate the average RGB color in the ROI
    average_color = np.mean(roi_rgb, axis=(0, 1))
    return average_color.astype(int)


# Function to store the data into a CSV file
def store_rgb_in_csv(rgb_value, csv_file='rgb_values.csv'):
    # Check if file exists
    file_exists = os.path.isfile(csv_file)

    # Open the file in append mode
    with open(csv_file, mode='a', newline='') as file:
        writer = csv.writer(file)

        # Write the header if the file doesn't exist
        if not file_exists:
            writer.writerow(['ID', 'Timestamp', 'RGB'])

        # Get the current timestamp
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Get the ID by counting the current number of rows (if file exists)
        if file_exists:
            with open(csv_file, mode='r') as read_file:
                existing_rows = sum(1 for row in read_file)
                id_counter = existing_rows
        else:
            id_counter = 1

        # Write the new row with ID, timestamp, and RGB
        writer.writerow([id_counter, timestamp, rgb_value])

rtsp_url = 'rtsp://root:AxiSqsad4!@192.168.0.90/axis-media/media.amp?resolution=1920x1080'

# Start video capture from webcam (usually index 0)
cap = cv2.VideoCapture(rtsp_url)

# Check if the webcam is opened correctly
if not cap.isOpened():
    raise ValueError("Could not open video capture device")

# Timer setup
start_time = time.time()  # Record the start time
duration = 10  # Time in seconds to wait

rgb_value_stored = False  # Flag to indicate whether we've stored the RGB value

while True:
    # Capture frame-by-frame
    ret, frame = cap.read()

    # If the frame was not successfully captured, break the loop
    if not ret:
        break

    # Get the frame dimensions (width and height)
    frame_height, frame_width = frame.shape[:2]

    # Define the window size dynamically (25% of the frame size)
    #window_width = int(frame_width * 0.25)
    #window_height = int(frame_height * 0.25)
    window_width = 500
    window_height = 500

    # Calculate the top-left corner of the window to center it
    x = (frame_width - window_width) // 2
    y = (frame_height - window_height) // 2

    # Draw a rectangle around the ROI (for visualization)
    cv2.rectangle(frame, (x, y), (x + window_width, y + window_height), (0, 0, 255), 2)

    # Get the average RGB color from the ROI
    avg_color = get_average_rgb_from_roi(frame, x, y, window_width, window_height)

    # Display the average color on the frame
    text = f"RGB: {avg_color}"
    cv2.putText(frame, text, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

    # Calculate the remaining time
    elapsed_time = time.time() - start_time
    remaining_time = max(0, int(duration - elapsed_time))

    # Display the remaining time as a countdown timer on the frame
    timer_text = f"Time left: {remaining_time}s"
    cv2.putText(frame, timer_text, (30, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)

    # Display the resulting frame
    cv2.imshow('Live Capture - Timer: 10s', frame)

    # Check if 10 seconds have passed
    if elapsed_time >= duration and not rgb_value_stored:
        # Store the RGB value in CSV
        print("10 seconds passed. Storing the RGB value:", avg_color)
        store_rgb_in_csv(avg_color)
        rgb_value_stored = True

    # Exit the loop after 10 seconds
    if elapsed_time >= duration:
        break

    # Allow OpenCV to handle GUI window refreshes (needed to display video)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

# Release the capture when done
cap.release()
cv2.destroyAllWindows()
