const fs = require('node:fs'),
  path = require('node:path');
const out = path.join(__dirname, 'app');
const icons = require('lucide');
const items =
  'Inbox ScanLine CircleCheck Clock3 CircleAlert Files FileText FileImage FolderOpen FolderInput Search Download ArrowDownToLine Archive ArchiveRestore ReceiptText Check CheckCheck CheckCircle2 Square Minus X Plus ChevronDown ChevronUp ChevronRight ChevronLeft CalendarDays FileDown Trash2 ArrowUpRight RefreshCcw RotateCw Settings2 ShieldCheck HardDrive Laptop HelpCircle CircleHelp Info Ellipsis MoreHorizontal ArrowDownUp SlidersHorizontal CheckSquare PanelRightClose ZoomIn ZoomOut Maximize2 Minimize2 ScanText Pencil LineChart Rows3 ArrowRight ListFilter Database NotebookText LoaderCircle TriangleAlert Copy ArrowLeft Sparkles FileSearch CloudOff Eye FolderPlus BadgeCheck MoveDown ClockArrowUp CalendarRange History MousePointerClick Keyboard LockKeyhole FileCheck2 FileStack PackageOpen ExternalLink'.split(
    ' ',
  );
const data = Object.fromEntries(items.filter((k) => icons[k]).map((k) => [k, icons[k]]));
fs.writeFileSync(path.join(out, 'icons.js'), 'const glyphs = ' + JSON.stringify(data) + ';\n');
console.log(
  'Missing icons',
  items.filter((k) => !icons[k]),
);
fs.copyFileSync(
  path.resolve(path.dirname(require.resolve('lucide')), '../../LICENSE'),
  path.join(out, 'Lucide-LICENSE.txt'),
);
const sharp = require('sharp');
(async () => {
  const logo = fs.readFileSync(path.join(out, 'logo.svg'));
  const sizes = [16, 24, 32, 48, 64, 128, 256];
  const header = Buffer.alloc(6 + 16 * sizes.length);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(sizes.length, 4);
  let offset = header.length;
  const images = [];
  for (const [i, s] of sizes.entries()) {
    const img = await sharp(logo, { density: 384 }).resize(s, s).png().toBuffer();
    images.push(img);
    const pos = 6 + 16 * i;
    header[pos] = header[pos + 1] = s % 256;
    header.writeUInt16LE(1, pos + 4);
    header.writeUInt16LE(32, pos + 6);
    header.writeUInt32LE(img.length, pos + 8);
    header.writeUInt32LE(offset, pos + 12);
    offset += img.length;
  }
  fs.writeFileSync(path.join(out, 'icon.ico'), Buffer.concat([header, ...images]));
})();
