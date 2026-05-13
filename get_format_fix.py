content = open('main.py').read()
old = '''def get_format(fmt: str, quality: str) -> str:
    """Always returns a working format string with multiple fallbacks."""
    if fmt == "mp3":
        return "bestaudio/best"
    # Video format with many fallbacks — never fails
    if quality == "best":
        return "bestvideo+bestaudio/best"
    q = quality.replace("p","")
    return (
        f"bestvideo[height<={q}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={q}]+bestaudio/"
        f"bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo+bestaudio/"
        f"best"
    )'''
new = '''def get_format(fmt: str, quality: str) -> str:
    if fmt == "mp3":
        return "bestaudio/best"
    return "best"'''
open('main.py','w').write(content.replace(old, new))
print("Done!")
