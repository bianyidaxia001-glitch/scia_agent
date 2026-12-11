/** F1 笔记两页截图。 */
import { launch, sleep } from "../_tool/_browser.mjs";

const TOKEN = process.argv[2];
const NOTE_ID = process.argv[3];
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(TOKEN);
  await b.goto("http://127.0.0.1:8000/notes", 4200);
  await b.screenshot("./_工作区/_shots/notes-list.png");
  if (NOTE_ID) {
    await b.goto(`http://127.0.0.1:8000/notes/${NOTE_ID}`, 3200);
    await b.screenshot("./_工作区/_shots/notes-detail.png");
  }
  console.log("ok");
  await b.close();
} catch (e) {
  await b.close();
  throw e;
}
