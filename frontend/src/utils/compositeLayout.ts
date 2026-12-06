/**
 * 拼图（多子图合成）的排布运算（B5-14）。
 *
 * ## 为什么排布要抽成纯函数
 *
 * 「3 图拼成 1 图」听起来是画布操作，但**真正容易错的是算术**：
 * 列数除不尽时最后一行怎么摆、间距算了几次、标号占的高度有没有进总高、
 * 图注在最后一行下面留多少空。这些一旦算错，导出图上就是「最后一列被裁掉」
 * 或「底部多一条白边」—— 而画布上不一定看得出来（用户看的是缩略）。
 *
 * 抽成纯函数之后每一处边界都能断言，而且**不需要 canvas**（jsdom 里
 * `getContext` 是 not implemented，任何依赖 ctx 的测试都测不了）。
 *
 * ## 与 B5-12 的口径关系
 *
 * 这里的 `widthPx` 由 `computeExportSize(物理宽, dpi)` 给出 —— 也就是说
 * **拼图的总宽就是投稿要求的物理宽度**，各子图的像素尺寸由列数自然推出。
 * 不另设一套「拼图导出尺寸」，否则同一份材料在两处导出会是两个物理尺寸。
 */

/** 一个子图的位置与标号。 */
export interface CompositeCell {
  /** 从 0 开始的序号（决定标号 a/b/c） */
  index: number;
  /** 标号字母（不含括号）：`a` … `z`、`aa` … */
  label: string;
  /** 图像可用区域：`contain` 拟合**到这个框**里（不裁切、不变形） */
  x: number;
  y: number;
  w: number;
  h: number;
  /** 标号文本的绘制位置（左基线，`textBaseline = "alphabetic"`） */
  labelX: number;
  labelY: number;
}

export interface CompositeOptions {
  /** 目标总宽（px）。由物理宽 + dpi 算出，见文件头注释 */
  widthPx: number;
  /** 列数。大于图片数时按图片数算（否则第一行左边挤一堆、右边全空） */
  columns: number;
  /** 单元格宽高比（w/h）。所有子图统一，见 `CELL_ASPECTS` */
  cellAspect: number;
  /** 子图之间的间距（px） */
  gapPx: number;
  /** 四周外边距（px） */
  marginPx: number;
  /** 每个子图**上方**留给标号的高度（px）。0 = 不画标号 */
  labelHeightPx: number;
  /** 图注区高度（px）。0 = 不画图注 */
  captionHeightPx: number;
  /** 最后一行与图注之间的空隙（px）。`captionHeightPx > 0` 时才计入 */
  captionGapPx: number;
}

export interface CompositeLayout {
  width: number;
  height: number;
  /** 实际使用的列数（已按图片数收敛） */
  columns: number;
  rows: number;
  cellW: number;
  cellH: number;
  cells: CompositeCell[];
  /** 图注文本的绘制起点（左上），`textBaseline = "top"` */
  captionX: number;
  captionY: number;
}

/**
 * 标号字母：0 → `a`，25 → `z`，26 → `aa`，27 → `ab`。
 *
 * 用「表格列名」那套进位法而不是 `a1/b1`：期刊里超过 26 张子图极罕见，
 * 但真到那时 `(aa)` 仍比 `(a1)` 像学术排版。
 */
export function panelLabel(index: number): string {
  if (!Number.isInteger(index) || index < 0) return "?";
  let n = index;
  let out = "";
  // 26 进制但没有 0：a..z 是 1..26，所以每轮先减 1 再取模
  do {
    out = String.fromCharCode(97 + (n % 26)) + out;
    n = Math.floor(n / 26) - 1;
  } while (n >= 0);
  return out;
}

/** 标号文本（带括号）。空标签返回空串，调用方据此跳过绘制。 */
export function panelLabelText(index: number): string {
  const letter = panelLabel(index);
  return letter === "?" ? "" : `(${letter})`;
}

/** 单元格宽高比选项。与 `Ratio` 分开：拼图允许「自适应」（按最宽的子图）。 */
export const CELL_ASPECTS: { key: string; label: string; value: number }[] = [
  { key: "4:3", label: "4:3", value: 4 / 3 },
  { key: "16:9", label: "16:9", value: 16 / 9 },
  { key: "1:1", label: "1:1", value: 1 },
  { key: "3:4", label: "3:4", value: 3 / 4 },
];

/**
 * 算出整张拼图的尺寸与每格的坐标。
 *
 * ## 最后一行不居中，左对齐
 *
 * 7 张图、3 列时最后一行只有 1 张。居中会让它孤零零悬在中间，
 * 读起来像「这张图特别重要」；期刊排版一律左对齐（(g) 与 (a) 对齐）。
 *
 * ## 单元格尺寸统一，子图 `contain` 拟合
 *
 * 不同子图的原图比例可能不同。**统一格子 + contain** 是唯一不会裁切、
 * 不会变形的方案 —— 代价是比例不一致时格子内留白。这个取舍是刻意的：
 * 「裁掉一块数据」和「留点白」在学术配图里不等价，前者是错。
 */
export function computeCompositeLayout(
  count: number,
  options: CompositeOptions,
): CompositeLayout {
  const total = Math.max(0, Math.floor(count));
  const width = Math.max(1, Math.round(options.widthPx));
  const margin = Math.max(0, options.marginPx);
  const gap = Math.max(0, options.gapPx);
  const labelH = Math.max(0, options.labelHeightPx);
  const captionH = total > 0 ? Math.max(0, options.captionHeightPx) : 0;
  const captionGap = captionH > 0 ? Math.max(0, options.captionGapPx) : 0;

  // 列数收敛：图片比列少时按图片数，否则第一行右边会空一大片
  const requested = Math.max(1, Math.floor(options.columns));
  const columns = total === 0 ? requested : Math.min(requested, total);
  const aspect = Number.isFinite(options.cellAspect) && options.cellAspect > 0 ? options.cellAspect : 4 / 3;

  const innerWidth = Math.max(1, width - margin * 2);
  // 负数保护：列数很多、宽度很窄时 cellW 会算成 0 或负；钳到 1 免得后续除零
  const cellW = Math.max(1, (innerWidth - gap * (columns - 1)) / columns);
  const cellH = Math.max(1, cellW / aspect);
  const rows = total === 0 ? 0 : Math.ceil(total / columns);

  const cells: CompositeCell[] = [];
  for (let index = 0; index < total; index += 1) {
    const row = Math.floor(index / columns);
    const col = index % columns;
    const x = margin + col * (cellW + gap);
    // 每格占「标号 + 图」，标号在图上方
    const y = margin + row * (labelH + cellH + gap) + labelH;
    cells.push({
      index,
      label: panelLabel(index),
      x,
      y,
      w: cellW,
      h: cellH,
      labelX: x,
      // 基线在图像区上沿再往下 3px：让标号的下缘与图之间留一点缝，
      // 贴太紧会看起来像图的一部分
      labelY: y - 3,
    });
  }

  const rowsHeight = rows === 0 ? 0 : rows * (labelH + cellH) + (rows - 1) * gap;
  const captionTop = margin + rowsHeight + captionGap;
  const height = Math.max(1, Math.round(captionTop + captionH + (rows === 0 ? margin : margin)));

  return {
    width,
    height,
    columns,
    rows,
    cellW,
    cellH,
    cells,
    captionX: margin,
    captionY: captionTop,
  };
}

/**
 * 把 `contain` 之后的实际绘制矩形算出来。
 *
 * 纯函数：给「格子」与「原图尺寸」，返回居中后不裁切的矩形。
 * 这样画布层只负责 `drawImage(img, ...rect)`，不用自己算比例
 * —— 那是最容易写反的一段（宽高比该乘还是该除）。
 */
export function containRect(
  cell: { x: number; y: number; w: number; h: number },
  image: { w: number; h: number },
): { x: number; y: number; w: number; h: number } {
  const imgW = image.w > 0 ? image.w : 1;
  const imgH = image.h > 0 ? image.h : 1;
  const scale = Math.min(cell.w / imgW, cell.h / imgH);
  const w = imgW * scale;
  const h = imgH * scale;
  return {
    x: cell.x + (cell.w - w) / 2,
    y: cell.y + (cell.h - h) / 2,
    w,
    h,
  };
}

/**
 * 按像素宽度折行（用于图注）。
 *
 * ## 为什么必须自己折
 *
 * canvas 的 `fillText` 不会自动换行 —— 一行画到画布外面就**静默截断**，
 * 用户看到的是「图注只显示了一半」，而代码里没有任何报错。
 *
 * ## 为什么要传 `measure` 而不是在这里读 ctx
 *
 * 这是它能在 jsdom 里被测试的唯一办法（jsdom 的 `getContext` 是
 * not implemented）。测试里传一个「每字符 10px」的假测量函数即可断言折行结果。
 *
 * ## 中英混排的断点策略
 *
 * 中文没有空格，必须逐字断；英文按词断，否则 `significant` 会被拆成
 * `signific` + `ant` 这种。折中办法：溢出时先找行内最后一个空格 ——
 * 若它落在行的后半段（≥50%）就在空格处断，否则才逐字断。
 * 阈值 50% 是为了避免「一行 40 个字里第 2 个字后面有个空格，
 * 结果整行只剩 2 个字」这种荒谬结果。
 */
export function wrapText(
  text: string,
  maxWidth: number,
  measure: (line: string) => number,
): string[] {
  const raw = String(text ?? "");
  if (raw.trim() === "") return [];
  const width = Math.max(1, maxWidth);
  const lines: string[] = [];

  // 作者手打的换行必须尊重（图注里常有「注：……\n数据来源：……」）
  for (const paragraph of raw.split(/\r?\n/)) {
    const source = paragraph.trimEnd();
    if (source === "") {
      lines.push("");
      continue;
    }
    if (measure(source) <= width) {
      lines.push(source);
      continue;
    }

    let line = "";
    for (const ch of source) {
      const next = line + ch;
      if (measure(next) <= width) {
        line = next;
        continue;
      }
      const spaceAt = line.lastIndexOf(" ");
      if (spaceAt >= line.length * 0.5 && spaceAt > 0) {
        lines.push(line.slice(0, spaceAt));
        // 空格本身不进下一行（否则下一行以空格开头，视觉上缩进了一格）
        line = line.slice(spaceAt + 1) + ch;
      } else {
        lines.push(line);
        line = ch;
      }
    }
    if (line !== "") lines.push(line);
  }

  // 结尾的空行去掉：作者在末尾多敲一个回车不该让图注区多一条空白
  while (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}
