#%%
#import my_utils.yuv
import cv2 as cv
import numpy as np
import av
from collections import deque

video_path = "/home/ps2014/Research/3D/2026_05_lego_desk_canon/canon/06_10_500mlux_rotating/NINJAU_S001_S001_T130.MOV"

show_rgb = True
start_frame = 0
frame_number = 0
BUFFER_SIZE = 100
frame_buffer = deque(maxlen=BUFFER_SIZE)

container = av.open(video_path)
decoder = container.decode(video=0)

def _get_next_frame():
    global frame_number
    frame = next(decoder, None)
    frame_idx = frame_number
    frame_number+=1
    return frame, frame_idx

def get_gray_frame(frame):
    # Create a grayscale representation for motion tracking (using standard luminance weights)
    # 0.299R + 0.587G + 0.114B
    gray_float = np.dot(frame.astype(np.float32)[..., :3], [0.299, 0.587, 0.114])        
    gray = cv.GaussianBlur(gray_float, (15, 15), 0)
    return gray

if show_rgb:
    def get_next_frame():
        frame, frame_idx = _get_next_frame()
        if frame is None:
            return None
        rgb_frame = frame.to_ndarray(format="bgr24")
        return rgb_frame, frame_idx
    
    def show_frame_number(frame, fn):
        text = f"Frame: {fn}"
        cv.putText(frame, text, (30, 50), cv.FONT_HERSHEY_SIMPLEX,
                1, (0, 255, 0), 2, cv.LINE_AA)
        
    def display_frame(frame, fn):
        show_frame_number(frame, fn+1)
        cv.imshow("RGB Frame", frame)

else:
    def get_next_frame():
        frame, frame_idx = _get_next_frame()
        if frame is None:
            return None
        Y = np.frombuffer(frame.planes[0], dtype=np.uint16).reshape(frame.height, frame.width)
        U = np.frombuffer(frame.planes[1], dtype=np.uint16).reshape(frame.height, frame.width // 2)
        V = np.frombuffer(frame.planes[2], dtype=np.uint16).reshape(frame.height, frame.width // 2)
        Y = Y.astype(np.float32) / 1023.0 
        U = U.astype(np.float32) / 1023.0
        V = V.astype(np.float32) / 1023.0
        return (Y, U, V), frame_idx
    
    def show_frame_number(frame, fn):
        text = f"Frame: {fn}"
        font_scale = 1.5
        thickness = 2
        cv.putText(frame, text, (30, 50), cv.FONT_HERSHEY_SIMPLEX,
                font_scale, 0, thickness+4, cv.LINE_AA)
        cv.putText(frame, text, (30, 50), cv.FONT_HERSHEY_SIMPLEX,
                font_scale, 255, thickness, cv.LINE_AA)    
        
    def display_frame(frame, fn):
        show_frame_number(frame[0], fn+1)
        cv.imshow("Y", frame[0])
        cv.imshow("U", frame[1])
        cv.imshow("V", frame[2])

pointer = 0

# TODO start filling the buffer before start frame is reached
for _ in range(start_frame):
    next(decoder, None)
    frame_number+=1

frame, frame_idx = get_next_frame()         
frame_buffer.append((frame_idx, frame))

while True:
    frame_idx, frame = frame_buffer[pointer]
    gray = get_gray_frame(frame)
    print(gray[:5, :5])
    if len(frame_buffer) > 1:
        prev_frame_idx, prev_frame = frame_buffer[pointer-1]
        prev_gray = get_gray_frame(prev_frame)
        frame_diff = np.absolute(gray - prev_gray)
        mean_motion = np.mean(frame_diff)
        print(f"Frames {frame_idx}-{prev_frame_idx}: Mean Motion = {mean_motion:.3f}")
        cv.imshow("Gray", gray/255)
        cv.imshow("Diff", frame_diff/255)
    #frame_diff = np.absolute(gray.astype(np.int32) - prev_gray.astype(np.int32))
    #mean_motion = np.mean(frame_diff)
    #print(f"Frame {idx}: Mean Motion = {mean_motion:.2f}")
    display_frame(frame, frame_idx)

    key = cv.waitKey(0) & 0xFF
    if key in (ord('q'), 27):
        break
    elif key == ord('.') or key == 83:  # Right arrow
        if pointer == len(frame_buffer) - 1:
            try:
                frame, frame_idx = get_next_frame()         
                frame_buffer.append((frame_idx, frame))
                #print(f"Appended frame {frame_idx} to buffer. In buffer: {[f[0] for f in frame_buffer]}")
                # If the buffer was already full, appending drops the oldest frame (index 0).
                # Therefore, our pointer stays at the end of the list.
                pointer = len(frame_buffer) - 1
            except StopIteration:
                print("Reached end of video")
                break
        else:
            # If we were looking at past frames, just move the pointer forward
            pointer += 1            
    elif key == ord(',') or key == 81:  # Left arrow
        if pointer > 0:
            pointer -= 1
        else:
            print(f"Cannot go further back. Reached the limit of the {BUFFER_SIZE}-frame history buffer!")
    #elif key == ord('a'):
    #    continue
    #elif key == ord('z'):
    #    continue
    #break

cv.destroyAllWindows()
