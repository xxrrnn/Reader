"""
经济学人高亮导入工具

用法:
    python -m new_economist [--csv CSV_PATH] [--deck DECK_NAME] [--verbose]
    
子命令:
    python -m new_economist.article_track_finder --epub EPUB --title TITLE
    python -m new_economist.track_matcher --epub EPUB
    python -m new_economist.audio_extractor MP3 SENTENCE
"""
from new_economist.pipeline import main


if __name__ == "__main__":
    main()
