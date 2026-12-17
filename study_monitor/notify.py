"""提醒输出：控制台 + Windows 系统提示音（winsound 是标准库，无额外依赖）。"""

MESSAGES = {
    "turned": "转头超过设定时间，回到屏幕前吧",
    "drowsy": "检测到闭眼或困倦，起来活动一下",
    "sedentary": "已经久坐很久，站起来走两步",
}


def notify(kind: str, sound: bool = True) -> None:
    print(f"[提醒] {MESSAGES.get(kind, kind)}", flush=True)
    if not sound:
        return
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        print("\a", end="", flush=True)
