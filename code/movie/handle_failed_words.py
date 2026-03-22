# -*- coding: utf-8 -*-
"""
处理失败的单词：
1. 记录失败的单词到failed_words.txt
2. 删除对应的mp3和jpg文件
"""
import os
import re
from pathlib import Path
from typing import List, Tuple


def parse_failed_words_from_terminal(terminal_file: str) -> List[Tuple[str, int, str]]:
    """
    从终端输出文件中解析失败的单词
    
    Args:
        terminal_file: 终端输出文件路径
        
    Returns:
        List of (word, sequence_number, reason) tuples
    """
    failed_words = []
    
    with open(terminal_file, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # 分别处理不同的失败情况
    
    # 1. 查找Cambridge Dictionary查找失败的情况
    # 先找到处理单词的行，然后找到对应的媒体文件序号
    lines = content.split('\n')
    current_word = None
    current_sequence = None
    
    for i, line in enumerate(lines):
        # 匹配处理单词的行：[72/107] 处理单词: bow out of
        word_match = re.match(r'\[(\d+)/\d+\] 处理单词: (.+)', line.strip())
        if word_match:
            current_word = word_match.group(2).strip()
            continue
        
        # 匹配媒体文件输出行来获取实际的序号：[成功] 音频: 200_bow_out_of.mp3
        media_match = re.match(r'\s*\[成功\] 音频: (\d+)_(.+?)\.mp3', line.strip())
        if media_match and current_word:
            current_sequence = int(media_match.group(1))
            continue
        
        # 匹配失败信息
        if "[错误] 无法获取单词信息" in line and current_word and current_sequence:
            # 查找具体失败的单词名称（在接下来几行中）
            failed_word_match = None
            for j in range(i, min(i+3, len(lines))):
                failed_match = re.search(r"单词 '(.+?)' 可能不存在于 Cambridge Dictionary", lines[j])
                if failed_match:
                    failed_word_match = failed_match
                    break
            
            if failed_word_match:
                failed_word = failed_word_match.group(1).strip()
                reason = "Cambridge Dictionary lookup failed"
                failed_words.append((current_word, current_sequence, reason))
                print(f"找到失败单词: {current_word} (序号: {current_sequence}, 查找词: {failed_word})")
            
            # 重置当前状态
            current_word = None
            current_sequence = None
    
    return failed_words


def get_media_files_for_word(audio_dir: Path, word: str, file_number: int) -> Tuple[Path, Path]:
    """
    获取指定单词对应的媒体文件路径
    
    Args:
        audio_dir: 音频目录
        word: 单词
        file_number: 文件序号
        
    Returns:
        Tuple of (mp3_path, jpg_path)
    """
    # 清理单词名称（与原代码逻辑保持一致）
    safe_word = re.sub(r'[^\w\s-]', '', word).strip().replace(' ', '_')
    
    # 构建文件路径（格式：数字_单词.扩展名）
    mp3_path = audio_dir / f"{file_number:03d}_{safe_word}.mp3"
    jpg_path = audio_dir / f"{file_number:03d}_{safe_word}.jpg"
    
    return mp3_path, jpg_path


def record_failed_word(failed_words_file: Path, word: str, file_number: int, reason: str):
    """
    记录失败的单词到文件
    
    Args:
        failed_words_file: 失败单词记录文件路径
        word: 失败的单词
        file_number: 文件序号
        reason: 失败原因
    """
    # 如果文件不存在，创建文件并添加头部
    if not failed_words_file.exists():
        with open(failed_words_file, 'w', encoding='utf-8') as f:
            f.write("# 失败的单词记录\n")
            f.write("# 格式：序号\t单词\t失败原因\t时间戳\n")
            f.write("# ================================================\n\n")
    
    # 追加失败记录
    from datetime import datetime
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    with open(failed_words_file, 'a', encoding='utf-8') as f:
        f.write(f"{file_number:03d}\t{word}\t{reason}\t{timestamp}\n")


def delete_media_files(mp3_path: Path, jpg_path: Path) -> Tuple[bool, bool]:
    """
    删除媒体文件
    
    Args:
        mp3_path: MP3文件路径
        jpg_path: JPG文件路径
        
    Returns:
        Tuple of (mp3_deleted, jpg_deleted)
    """
    mp3_deleted = False
    jpg_deleted = False
    
    # 删除MP3文件
    if mp3_path.exists():
        try:
            mp3_path.unlink()
            mp3_deleted = True
            print(f"  [删除] 已删除音频文件: {mp3_path.name}")
        except Exception as e:
            print(f"  [错误] 删除音频文件失败: {e}")
    else:
        print(f"  [跳过] 音频文件不存在: {mp3_path.name}")
    
    # 删除JPG文件
    if jpg_path.exists():
        try:
            jpg_path.unlink()
            jpg_deleted = True
            print(f"  [删除] 已删除图片文件: {jpg_path.name}")
        except Exception as e:
            print(f"  [错误] 删除图片文件失败: {e}")
    else:
        print(f"  [跳过] 图片文件不存在: {jpg_path.name}")
    
    return mp3_deleted, jpg_deleted


def handle_failed_words(project_dir: Path, terminal_file: str):
    """
    处理失败的单词
    
    Args:
        project_dir: 项目目录（如 Gone Girl）
        terminal_file: 终端输出文件路径
    """
    print("="*60)
    print("处理失败的单词")
    print("="*60)
    
    # 确定音频目录
    audio_dir = project_dir / "audio"
    if not audio_dir.exists():
        print(f"错误: 音频目录不存在: {audio_dir}")
        return
    
    # 失败单词记录文件
    failed_words_file = audio_dir / "failed_words.txt"
    
    # 从终端输出解析失败的单词
    print("正在从终端输出解析失败的单词...")
    failed_words = parse_failed_words_from_terminal(terminal_file)
    
    if not failed_words:
        print("未找到失败的单词记录")
        return
    
    print(f"找到 {len(failed_words)} 个失败的单词:")
    
    # 处理每个失败的单词
    for word, file_number, reason in failed_words:
        print(f"\n处理失败单词: {word} (序号: {file_number:03d})")
        
        # 获取对应的媒体文件路径
        mp3_path, jpg_path = get_media_files_for_word(audio_dir, word, file_number)
        
        # 记录失败信息
        print(f"  [记录] 记录失败信息到: {failed_words_file.name}")
        record_failed_word(failed_words_file, word, file_number, reason)
        
        # 删除媒体文件
        print(f"  [清理] 删除对应的媒体文件...")
        delete_media_files(mp3_path, jpg_path)
    
    print(f"\n处理完成！")
    print(f"失败记录已保存到: {failed_words_file}")
    print(f"共处理 {len(failed_words)} 个失败的单词")


def main():
    """主函数 - 处理Gone Girl项目的失败单词"""
    # 项目目录
    base_dir = Path(__file__).parent.parent.parent
    project_dir = base_dir / "data" / "source" / "Gone Girl"
    
    # 终端输出文件（需要根据实际情况调整）
    terminal_file = r"c:\Users\xrn\.cursor\projects\g-Code-Python-Project-Reader\terminals\1.txt"
    
    if not Path(terminal_file).exists():
        print(f"错误: 终端文件不存在: {terminal_file}")
        print("请提供正确的终端文件路径")
        return
    
    # 处理失败的单词
    handle_failed_words(project_dir, terminal_file)


if __name__ == '__main__':
    main()