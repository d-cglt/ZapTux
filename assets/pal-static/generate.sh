#!/bin/sh
# Regenerates and overwrites the offline static clip; requires FFmpeg with libx264 and AAC (override with FFMPEG).
set -eu

output_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

"${FFMPEG:-ffmpeg}" -hide_banner -y \
    -f lavfi -i 'color=c=gray:s=480x270:r=50:d=4,format=yuv444p,noise=c0s=100:c0f=t+u:c0_seed=42:c1s=24:c1f=t+u:c1_seed=43:c2s=24:c2f=t+u:c2_seed=44,eq=contrast=2.5,scale=720:576:flags=bilinear,setsar=64/45,format=yuv420p' \
    -f lavfi -i 'anoisesrc=color=white:amplitude=0.025:sample_rate=48000:duration=4:seed=42,highpass=f=300,lowpass=f=9000,afade=t=in:st=0:d=0.01,afade=t=out:st=3.99:d=0.01' \
    -c:v libx264 -preset medium -crf 18 -g 50 \
    -c:a aac -ar 48000 -ac 1 \
    "$output_dir/pal-static.mp4"
