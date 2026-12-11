/** 论文视图是不是被压扁了？量编辑器与大纲的实际高度。 */
import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  for (const [label, url] of [
    ["独立 /papers", "http://127.0.0.1:8000/papers"],
    ["外壳 ?view=paper", "http://127.0.0.1:8000/write?view=paper"],
  ]) {
    await b.goto(url, 6200);
    const r = await b.evaluate(`(() => {
      const body = document.querySelector('.wb__body') || document.querySelector('.layout__main');
      const ea = document.querySelector('.paper-editor, .paper-main, [class*="paper-edit"]');
      const outline = document.querySelector('[class*="outline"]');
      const ta = document.querySelector('textarea');
      return {
        bodyH: body ? Math.round(body.getBoundingClientRect().height) : null,
        bodyScroll: body?.scrollHeight ?? null,
        editorH: ea ? Math.round(ea.getBoundingClientRect().height) : null,
        outlineH: outline ? Math.round(outline.getBoundingClientRect().height) : null,
        textareaH: ta ? Math.round(ta.getBoundingClientRect().height) : null,
        // 末元素是否被裁
        lastBottom: (() => {
          const kids = [...body.children];
          const last = kids[kids.length - 1];
          return last ? Math.round(last.getBoundingClientRect().bottom) : null;
        })(),
        bodyBottom: body ? Math.round(body.getBoundingClientRect().bottom) : null,
      };
    })()`);
    console.log(label, "→", JSON.stringify(r));
  }
  await b.close();
} catch (e) { await b.close(); throw e; }
