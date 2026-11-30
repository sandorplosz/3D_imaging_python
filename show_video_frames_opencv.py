#%%
import cv2
# Note that OpenCV display gets broken if av is installed!!

video_path = "/home/ps2014/Research/3D/2026_05_lego_desk_canon/canon/06_10_500mlux_rotating/NINJAU_S001_S001_T130.MOV"

def video_frame_browser(video_path):
    cap = cv2.VideoCapture(video_path, cv2.CAP_FFMPEG)

    if not cap.isOpened():
        print("Error opening video")
        return

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    current_frame = 0

    def show_frame(frame_idx):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret:
            return None

        # Overlay frame info
        text = f"Frame: {frame_idx} / {total_frames - 1}"
        cv2.putText(frame, text, (30, 50),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1, (0, 255, 0), 2, cv2.LINE_AA)

        return frame

    while True:
        frame = show_frame(current_frame)
        if frame is None:
            print("Reached invalid frame")
            break

        cv2.imshow("Video Browser", frame)

        key = cv2.waitKey(0) & 0xFF

        if key in (ord('q'), 27):
            break
        elif key == ord('.') or key == 83:  # Right arrow
            current_frame = min(current_frame + 1, total_frames - 1)
        elif key == ord(',') or key == 81:  # Left arrow
            current_frame = max(current_frame - 1, 0)
        elif key == ord('a'):
            current_frame = min(current_frame + 10, total_frames - 1)
        elif key == ord('z'):
            current_frame = max(current_frame - 10, 0)

    cap.release()
    cv2.destroyAllWindows()


video_frame_browser(video_path)
