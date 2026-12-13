"""The ffmpeg command that turns the H.264 stream into virtual camera frames."""

ROTATIONS = {0: [], 90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}
OUTPUTS = ["1280x720", "1920x1080", "3840x2160"]
PREVIEW = (480, 270)


def ffmpeg_args(device, output, flip_h=False, flip_v=False, rotation=0, preview=False):
    """Arguments for ffmpeg: H.264 on stdin, fixed size video to `device`, raw RGB preview on stdout.

    The virtual camera keeps one size whatever the phone sends, because some readers freeze on a change.
    """
    width, height = output.split("x")
    chain = ["hflip"] * flip_h + ["vflip"] * flip_v + ROTATIONS[rotation]
    chain += [f"scale={width}:{height}:force_original_aspect_ratio=decrease",
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2", "format=yuv420p"]
    graph = "[0:v]" + ",".join(chain)
    if preview:
        graph += f",split[out][small];[small]fps=15,scale={PREVIEW[0]}:{PREVIEW[1]},format=rgb24[preview]"
    else:
        graph += "[out]"
    # Do not add -fflags nobuffer: with this input it throws frames away.
    args = ["-nostdin", "-v", "error", "-flags", "low_delay", "-probesize", "32", "-analyzeduration", "0",
            "-f", "h264", "-i", "pipe:0", "-filter_complex", graph,
            "-map", "[out]", "-fps_mode", "passthrough", "-f", "v4l2", device]
    if preview:
        args += ["-map", "[preview]", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    return args
