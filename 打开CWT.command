#!/bin/bash
cd "$(dirname "$0")" || exit 1
for python in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$python" ] && "$python" -c 'import sys, tkinter; assert sys.version_info >= (3, 9) and tkinter.TkVersion >= 8.6' 2>/dev/null; then
    exec "$python" codex_scheduler.py
  fi
done
printf '找不到带 Tk 8.6 或更高版本的 Python 3。请安装 python.org 提供的 macOS Python 3。\n'
read -r -p '按回车退出' _
