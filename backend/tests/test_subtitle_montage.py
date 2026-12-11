import io
import json

import pytest
from PIL import Image

from app.services import subtitle_montage as montage
from app.services.frame_subtitle import BandWindow, SubtitleFrame


def test_full_hero_then_only_subsequent_subtitle_bands():
    image = montage.montage_image(Image.new('RGB', (100, 60), 'red'), [
        Image.new('RGB', (100, 10), color) for color in ['green', 'blue', 'yellow']])
    assert image.size == (100, 80)
    assert image.getpixel((50, 30)) == (255, 0, 0)
    assert image.getpixel((50, 65)) == (0, 0, 255)
    assert image.getpixel((50, 75)) == (255, 255, 0)


def test_real_subtitle_range_keeps_full_frame_and_order(tmp_path, monkeypatch):
    monkeypatch.setattr(montage, 'media_info', lambda _: (30, 100, 60))
    monkeypatch.setattr(montage, 'detect_windows', lambda *a: [BandWindow(0, 30, .8, .95, False)])
    monkeypatch.setattr(montage, 'select_frames', lambda *a, **kw: iter([
        SubtitleFrame(2, 5, Image.new('RGB', (100, 10), 'green'), False),
        SubtitleFrame(5, 8, Image.new('RGB', (100, 10), 'blue'), False)]))
    times = []
    def hero(_, at):
        times.append(at)
        return Image.new('RGB', (100, 60), 'red')
    monkeypatch.setattr(montage, 'frame_image', hero)
    marker = '<!-- limo-source-range: ' + json.dumps({'start': 2, 'end': 8, 'segments': []}) + ' -->'
    result = montage.render_source_ranges('说明\n\n' + marker, 'video.mp4', tmp_path)
    assert '![原片字幕拼图]' in result and '00:02' in result and '00:08' in result
    assert 'limo-source-range' not in result
    assert times == [4.8]
    with Image.open(next((tmp_path / 'assets').glob('*.png'))) as image:
        assert image.size == (100, 70)
        assert image.getpixel((50, 65)) == (0, 0, 255)


def test_manual_endpoint_shares_montage_and_rejects_reversed_range(tmp_path, monkeypatch):
    from app.routers.ingest import get_frame_quote_image
    from app.core.errors import AppError
    (tmp_path / 'bands').mkdir()
    for i, color in enumerate(['green', 'blue']):
        Image.new('RGB', (100, 10), color).save(tmp_path / 'bands' / f'{i:05d}.png')
    (tmp_path / 'frame_subtitle.json').write_text(json.dumps({'lines': [
        {'t': 1, 'until': 3, 'text': '首句'}, {'t': 3, 'until': 5, 'text': '次句'}]}), encoding='utf-8')
    video = tmp_path / 'video.mp4'
    video.touch()
    class Store:
        def get_transcript(self, _):
            return {'engine': 'frame_subtitle', 'sourceFilePath': str(video)}
        def get_doc_dir(self, _):
            return tmp_path
    monkeypatch.setattr(montage, 'frame_image', lambda *a: Image.new('RGB', (100, 60), 'red'))
    response = get_frame_quote_image('tr_test', 0, 'montage', Store(), end=1, left=0, right=0)
    with Image.open(io.BytesIO(response.body)) as image:
        assert image.size == (100, 70)
        assert image.getpixel((50, 65)) == (0, 0, 255)
    with pytest.raises(AppError) as err:
        get_frame_quote_image('tr_test', 1, 'montage', Store(), end=0, left=0, right=0)
    assert err.value.code == 'FRAME_QUOTE_RANGE'
    video.unlink()
    response = get_frame_quote_image('tr_test', 0, 'montage', Store(), end=1, left=0, right=0)
    with Image.open(io.BytesIO(response.body)) as image:
        assert image.size == (100, 20)  # 缺原片仍保留首尾全部已保存字幕。

def test_scene_cut_does_not_repeat_identical_adjacent_subtitle(tmp_path, monkeypatch):
    from PIL import ImageDraw
    first = Image.new('RGB', (200, 20), 'black')
    ImageDraw.Draw(first).text((65, 2), 'same subtitle', fill='white')
    second = first.copy()
    ImageDraw.Draw(second).rectangle((0, 0, 10, 20), fill='#101010')
    monkeypatch.setattr(montage, 'media_info', lambda _: (30, 200, 100))
    monkeypatch.setattr(montage, 'detect_windows', lambda *a: [BandWindow(0, 30, .8, .95, False)])
    monkeypatch.setattr(montage, 'select_frames', lambda *a, **kw: iter([
        SubtitleFrame(1, 2, first, False), SubtitleFrame(2, 3, second, False)]))
    monkeypatch.setattr(montage, 'frame_image', lambda *a: Image.new('RGB', (200, 100), 'red'))
    marker = '<!-- limo-source-range: ' + json.dumps({'start': 1, 'end': 3, 'segments': []}) + ' -->'
    montage.render_source_ranges(marker, 'video.mp4', tmp_path)
    with Image.open(next((tmp_path / 'assets').glob('*.png'))) as image:
        assert image.size == (200, 100)  # 首句在完整帧中，切镜头后的同句不再追加。

def test_montage_frame_selection_preserves_different_subtitle_sentences(monkeypatch):
    import asyncio
    from PIL import ImageDraw
    from app.services import frame_subtitle as subtitles
    a, b = [Image.new('RGB', (200, 100), 'black') for _ in range(2)]
    ImageDraw.Draw(a).text((70, 82), 'AA', fill='white')
    ImageDraw.Draw(b).text((70, 82), 'BBBB', fill='white')
    monkeypatch.setattr(subtitles, '_frames', lambda *args, **kw: iter([frame.copy() for frame in [a,a,a,a,b,b,b,b]]))
    result = list(subtitles.select_frames('video.mp4', BandWindow(1,3,.8,1,False),
                                         200,100,asyncio.Event(),merge_growing=False))
    assert [(row.start,row.end) for row in result] == [(1,2),(2,3)]
    assert result[0].image.tobytes() != result[1].image.tobytes()

@pytest.mark.parametrize('before,after', [
    ('编程类在岗人数减少约27%', '编程类在岗人数减少约28%'),
    ('可以删除这个文件', '不可以删除这个文件'),
    ('结果是成功', '结果是失败'),
])
def test_dedup_keeps_changed_digits_negation_and_words(before, after):
    import numpy as np
    from PIL import ImageDraw
    from app.services.frame_subtitle import _mask
    masks = []
    for text in [before, after]:
        image = Image.new('RGB', (800, 48), 'black')
        ImageDraw.Draw(image).text((20, 4), text, font=montage._font(30), fill='white')
        masks.append(np.asarray(_mask(image)) > 30)
    assert not montage._same_subtitle(*masks)


def test_dedup_tolerates_scattered_noise_but_keeps_local_character_change():
    import numpy as np
    previous = np.zeros((30,600), dtype=bool)
    # 等宽字形，模拟散布全句的少量压缩噪声。
    for x in range(20,580,20):
        previous[5:25,x:x+10] = True
    noisy = previous.copy()
    for x in range(20,580,20):
        noisy[5,x] = False
        noisy[25,x+1] = True
    assert montage._same_subtitle(previous, noisy)
    changed_digit = previous.copy()
    changed_digit[10:20,101:105] = False
    assert not montage._same_subtitle(previous, changed_digit)
