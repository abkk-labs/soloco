"""生成详情面板截图对比用的状态卡（照抄 board/设计稿/DetailDemo.dc.html 里的 FX 数据），写到 $SHOT_DIR/detail/。

每个 demo 场景一个项目目录（目录名 = 场景名），项目目录下是和 demo 一样的任务文件夹，
所以面板上的“文件位置”和 demo 一致。同目录文件的修改时间按 demo 设好（git 不保存修改时间，所以每次重新生成）。
长项目名单独放进 config-longname.json：和 Driftwood 放在一起时首字相同，看板会改用前两个字。
"""
import json
import os
import shutil
import tempfile
from datetime import datetime

S = os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(), 'soloco-shots')
OUT = os.path.join(S, 'detail')

BODY_NORMAL = '\n'.join([
    '- 2026-12-01 10:20：项目负责人派活，任务包见本目录 `任务包.md`。',
    '- 2026-12-02 09:15：产品经理补充验收标准：同一用户最多 3 个导出任务排队，超出时提示**稍后再试**。',
    '- 2026-12-03 14:30：架构师定方案：用数据库表做队列，不引入新组件。',
    '  - 排队顺序按创建时间',
    '  - 失败自动重试 2 次，仍失败标记为 `failed`',
    '- 2026-12-05 11:00：工程师开始开发，说明见 `开发说明.md`。',
    '- 2026-12-06 17:45：队列表和入队接口完成，单元测试通过。',
    '- 2026-12-07 18:40：开始做进度通知，参考 [浏览器通知说明](https://example.com/docs/notification)。'])
BODY_STUCK = '\n'.join([
    '- 2026-12-01 10:20：项目负责人派活，任务包见本目录 `任务包.md`。',
    '- 2026-12-02 16:05：工程师交付，测试打回：**并发导出时排队顺序错乱**。',
    '- 2026-12-03 18:40：第二次打回，失败用例见 `测试报告.md`。'])


def long_body():
    tpl = [
        lambda i: f'工程师提交第 {i} 批修改，自测通过。',
        lambda i: f'测试回归 {i} 个用例，全部通过。',
        lambda i: '日志在 `<项目目录>/2026-11-20-批量导入去重/logs/import-worker/2026-12-03T02-14-55.812Z-retry-attempt-3-of-5.log`，重复行集中在第二个分片。',
        lambda i: '去重查询改为 `SELECT id, user_id, checksum, created_at FROM import_rows WHERE batch_id = ? AND checksum IN (SELECT checksum FROM import_rows GROUP BY checksum HAVING COUNT(*) > 1) ORDER BY created_at ASC`。',
        lambda i: '参考 [https://example.com/docs/data-import/deduplication/strategies/checksum-vs-natural-key?version=2026-11&lang=zh#comparison-table](https://example.com/docs/data-import/deduplication/strategies/checksum-vs-natural-key?version=2026-11&lang=zh#comparison-table)。',
        lambda i: '架构师确认分片大小保持 **5 000 行**，不再调整。',
    ]
    lines = []
    for i in range(44):
        day, h, m = 1 + i // 7, 9 + (i * 3) % 10, (i * 17) % 60
        lines.append(f'- 2026-12-0{day} {h:02d}:{m:02d}：' + tpl[i % len(tpl)](i + 1))
        if i % 8 == 5:
            lines += ['  - 第一步：按 checksum 分组', '  - 第二步：保留最早一行', '  - 第三步：其余写入 `import_rows_dup` 备查']
        if i == 20:
            lines += ['', '## 第二轮测试', '']
        if i == 30:
            lines += ['```', 'batch=7  rows=5000  dup=213  kept=4787', 'batch=8  rows=5000  dup=0    kept=5000', '```']
    lines.append('- 2026-12-07 20:50：最后一批导入完成，等测试确认。')
    return '\n'.join(lines)


RAW = '\n'.join(['项目: Birch', '任务: 搜索结果高亮', '档位 中', '当前环节: 测试', '状态: 进行中', '返工次数: 0', '等你决定: 无',
                 '更新时间: 2026-12-06 11:20', '', '- 2026-12-05 14:00：工程师交付。', '- 2026-12-06 11:20：测试开始回归。'])


def fx(p, n, s, r, st, rw, ask, u, d, body, files, drop=()):
    return dict(p=p, n=n, s=s, r=r, st=st, rw=rw, ask=ask, u=u, dir=d, body=body, files=files, drop=drop)


FX = {
    'normal': fx('Meadow', '导出任务排队', '中', '工程师', '进行中', '0', '无', '2026-12-07 18:40', '2026-12-01-导出任务排队', BODY_NORMAL, [('任务包.md', '12-01 10:20'), ('开发说明.md', '12-05 11:00')]),
    'todo': fx('Birch', '列表分页加载', '大', '产品经理', '待开始', '0', '无', '2026-12-07 10:00', '2026-12-07-列表分页加载', '- 2026-12-07 10:00：项目负责人派活，任务包见本目录 `任务包.md`。', [('任务包.md', '12-07 10:00')]),
    'wait': fx('Summit', '通知设置页', '中', '设计师', '等你决定', '0', '通知设置页有两版：A 版按渠道分组（邮件 / 站内 / 推送），B 版按事件分组（评论 / 提醒 / 系统）。A 版开发量小一半，B 版更符合用户找设置的习惯。选哪一版？另外，这一期要不要支持“免打扰时段”？', '2026-12-07 16:20', '2026-12-04-通知设置页',
               '\n'.join(['- 2026-12-04 09:30：项目负责人派活。', '- 2026-12-05 15:10：产品经理给出需求，见 `任务包.md`。', '- 2026-12-07 16:20：设计师交付 A、B 两版，等 kk 选。']), [('任务包.md', '12-04 09:30'), ('设计说明.md', '12-07 16:20')]),
    'rework': fx('Birch', '搜索结果高亮', '小', '测试', '返工中', '1', '无', '2026-12-07 15:02', '2026-12-05-搜索结果高亮',
                 '\n'.join(['- 2026-12-05 10:00：项目负责人派活。', '- 2026-12-06 18:30：工程师交付。', '- 2026-12-07 15:02：测试打回：**中文分词时高亮位置偏移一个字**，复现步骤见 `测试报告.md`。']), [('任务包.md', '12-05 10:00'), ('测试报告.md', '12-07 15:02')]),
    'done': fx('Meadow', '登录态续期', '小', '运维', '已完成', '0', '无', '2026-12-06 17:00', '2026-12-02-登录态续期',
               '\n'.join(['- 2026-12-02 09:00：项目负责人派活。', '- 2026-12-04 16:20：工程师交付，测试通过。', '- 2026-12-06 17:00：运维上线，观察 24 小时无异常。']), [('任务包.md', '12-02 09:00'), ('上线记录.md', '12-06 17:00')]),
    'stuckRw': fx('Meadow', '导出任务排队', '中', '工程师', '返工中', '2', '无', '2026-12-07 11:05', '2026-12-01-导出任务排队', BODY_STUCK.replace('2026-12-03 18:40', '2026-12-07 11:05'), [('任务包.md', '12-01 10:20'), ('测试报告.md', '12-07 11:05')]),
    'stuckDays': fx('Driftwood', '批量导入去重', '大', '架构师', '进行中', '0', '无', '2026-12-02 09:30', '2026-11-28-批量导入去重', '\n'.join(['- 2026-11-28 10:00：项目负责人派活。', '- 2026-12-02 09:30：架构师开始评估两种去重方案。']), [('任务包.md', '11-28 10:00')]),
    'stuckBoth': fx('Meadow', '导出任务排队', '中', '工程师', '返工中', '2', '无', '2026-12-03 18:40', '2026-12-01-导出任务排队', BODY_STUCK, [('任务包.md', '12-01 10:20'), ('开发说明.md', '12-02 11:00'), ('测试报告.md', '12-03 18:40')]),
    'waitStuck': fx('Summit', '列表分页加载', '中', '项目负责人', '等你决定', '0', '分页改成“加载更多”按钮，还是无限滚动？', '2026-12-02 16:00', '2026-11-30-列表分页加载', '\n'.join(['- 2026-11-30 11:00：产品经理提出两种方案。', '- 2026-12-02 16:00：项目负责人整理利弊，等 kk 决定。']), [('任务包.md', '11-30 11:00')]),
    'long': fx('Driftwood', '批量导入去重', '大', '测试', '进行中', '1', '无', '2026-12-07 20:50', '2026-11-20-批量导入去重', long_body(),
               [('任务包.md', '11-20 09:00'), ('开发说明.md', '12-01 10:00'), ('测试报告.md', '12-07 20:50'), ('分片核对结果-第二轮-2026-12-05-最终版-确认后不要再改.md', '12-05 18:10')]),
    'nobody': fx('Birch', '通知设置页', '小', '项目负责人', '待开始', '0', '无', '2026-12-07 20:10', '2026-12-07-通知设置页', '', []),
    'errMissing': fx('Meadow', '搜索结果高亮', None, '工程师', '进行中', '0', '无', None, '2026-12-04-搜索结果高亮', '- 2026-12-04 10:00：项目负责人派活。', [('任务包.md', '12-04 10:00')]),
    'errValue': fx('Birch', '批量导入去重', '中', '测试', '做完了', '两次', '无', '2026-12-06 10:00', '2026-12-01-批量导入去重', '- 2026-12-06 10:00：测试回归通过。', [('任务包.md', '12-01 09:00')]),
    'updated': fx('Meadow', '导出任务排队', '中', '工程师', '进行中', '0', '无', '2026-12-07 21:20', '2026-12-01-导出任务排队', BODY_NORMAL + '\n- 2026-12-07 21:20：进度通知完成，提交测试。', [('任务包.md', '12-01 10:20'), ('开发说明.md', '12-07 21:20')]),
    'longname': fx('Driftwood 移动端重构二期 · 离线同步与冲突合并子项目', 'Driftwood 客户端在弱网和离线状态下的批量导入去重：本地队列合并、服务端幂等校验，冲突时保留双方版本并提示用户手动选择', '大', '工程师', '进行中', '0', '无', '2026-12-07 19:30', '2026-12-06-客户端离线批量导入去重与冲突合并',
                   '\n'.join(['- 2026-12-06 10:00：项目负责人派活。', '- 2026-12-07 19:30：工程师完成本地队列合并。']), [('任务包.md', '12-06 10:00')]),
}
FX['gone'] = dict(FX['normal'])  # 截图前删掉这张卡


def stamp(md):
    return datetime.strptime('2026-' + md, '%Y-%m-%d %H:%M').timestamp()


def card_text(f):
    rows = [('项目', f['p']), ('任务', f['n']), ('档位', f['s']), ('当前环节', f['r']), ('状态', f['st']),
            ('返工次数', f['rw']), ('等你决定', f['ask']), ('更新时间', f['u'])]
    head = '\n'.join(f'{k}: {v}' for k, v in rows if v is not None)
    return f'---\n{head}\n---\n' + (f'\n{f["body"]}\n' if f['body'] else '')


def write(key, folder, text=None, raw_bytes=None, files=()):
    d = os.path.join(OUT, key, folder)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, '状态.md'), 'wb') as fh:
        fh.write(raw_bytes if raw_bytes is not None else text.encode('utf-8'))
    for name, mt in files:
        path = os.path.join(d, name)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('截图用占位文件\n')
        os.utime(path, (stamp(mt), stamp(mt)))


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    projects = []
    for key, f in FX.items():
        write(key, f['dir'], card_text(f), files=f['files'])
        if key != 'longname':
            projects.append({'name': key, 'path': key})
    write('errNoFm', '2026-12-05-搜索结果高亮', RAW, files=[('任务包.md', '12-05 10:00')])
    write('readfail', '2026-12-03-通知设置页', raw_bytes=b'---\n\xff\xfe\xfa not utf-8\n')
    projects += [{'name': 'Birch', 'path': 'errNoFm'}, {'name': 'Summit', 'path': 'readfail'}]
    with open(os.path.join(OUT, 'config.json'), 'w', encoding='utf-8') as fh:
        json.dump({'stale_days': 3, 'projects': projects}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, 'config-longname.json'), 'w', encoding='utf-8') as fh:
        json.dump({'stale_days': 3, 'projects': [{'name': 'longname', 'path': 'longname'}]}, fh, ensure_ascii=False, indent=1)
    print('已生成', OUT, len(projects) + 1, '个场景')


if __name__ == '__main__':
    main()
