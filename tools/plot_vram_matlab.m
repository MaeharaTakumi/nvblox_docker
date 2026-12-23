% nvblox_node の VRAM の推移を描く。横軸は bag の再生を始めてからの時間。
% 入力：maps/runs/vram_c1_c3_vox010.csv（plot_vram.py が書く condition, time_s, vram_mib）
% 出力：同じ場所の vram_c1_c3_vox010_matlab_gb.png と .fig（VRAM は GB = 10^9 バイト）

% ---------- パラメータ ----------
runsDir = fullfile(fileparts(mfilename('fullpath')), '..', 'maps', 'runs');
csvPath = fullfile(runsDir, 'vram_c1_c3_vox010.csv');
outStem = fullfile(runsDir, 'vram_c1_c3_vox010_matlab_gb');
yRange = [0 1.2];           % 縦軸の範囲 [GB]
gbPerMib = 2^20 / 1e9;      % MiB → GB
lineWidth = 2;
fontSize = 14;
resolutionDpi = 300;

% ---------- 読み込み ----------
data = readtable(csvPath, 'TextType', 'string', 'Encoding', 'UTF-8');
conditions = unique(data.condition, 'stable');

% ---------- 描画 ----------
fig = figure('Color', 'w', 'Position', [100 100 900 500]);
ax = axes(fig);
hold(ax, 'on');
for i = 1:numel(conditions)
    rows = data.condition == conditions(i);
    stairs(ax, data.time_s(rows), data.vram_mib(rows) * gbPerMib, 'LineWidth', lineWidth, 'DisplayName', conditions(i));
end
hold(ax, 'off');
xlim(ax, [0 max(data.time_s)]);
ylim(ax, yRange);
xlabel(ax, 'Time t (s)');
ylabel(ax, 'VRAM [GB]');
set(ax, 'FontSize', fontSize, 'FontName', 'Noto Sans CJK JP');
box(ax, 'on');
grid(ax, 'on');
legend(ax, 'Location', 'southeast');

% ---------- 保存 ----------
exportgraphics(fig, [outStem '.png'], 'Resolution', resolutionDpi);
savefig(fig, [outStem '.fig']);
