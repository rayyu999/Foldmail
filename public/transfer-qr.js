// 仅桌面端按需加载本地 ZXing。Android 由原生端扫码或选择图片。
(() => {
  "use strict";
  if (!window.foldmailRequest || window.foldmailPlatform === "android") return;
  let pending;

  function library() {
    if (!pending) pending = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "zxing.min.js";
      script.onload = () => resolve(window.ZXing);
      script.onerror = () => {
        pending = null;
        reject(new Error("无法加载二维码组件，请重新打开 Foldmail。"));
      };
      document.head.append(script);
    });
    return pending;
  }

  async function draw(canvas, invitation) {
    const qr = await library();
    const hints = new Map([[qr.EncodeHintType.ERROR_CORRECTION, "M"]]);
    const matrix = new qr.QRCodeWriter().encode(invitation, qr.BarcodeFormat.QR_CODE, 0, 0, hints);
    // 保留四周的白边。每个码点使用整数个像素，避免截图时出现灰色边缘。
    const size = matrix.getWidth();
    const scale = Math.max(1, Math.floor(288 / size));
    canvas.width = canvas.height = size * scale * 2;
    canvas.style.width = size * scale + "px";
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.scale(scale * 2, scale * 2);
    ctx.fillStyle = "#000";
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) if (matrix.get(x, y)) ctx.fillRect(x, y, 1, 1);
    }
  }

  // 限制压缩前的像素数。只读取 PNG 的 IHDR 或 JPEG 的首个帧头，实际解码交给浏览器。
  function dimensions(bytes) {
    const view = new DataView(bytes);
    if (view.getUint32(0) === 0x89504e47 && view.getUint32(4) === 0x0d0a1a0a &&
        view.getUint32(8) === 13 && view.getUint32(12) === 0x49484452) {
      return [view.getUint32(16), view.getUint32(20)];
    }
    if (view.getUint16(0) !== 0xffd8) return null;
    let pos = 2;
    while (pos + 9 <= view.byteLength && view.getUint8(pos++) === 0xff) {
      while (view.getUint8(pos) === 0xff) pos++;
      const marker = view.getUint8(pos++);
      const size = view.getUint16(pos);
      if (size < 2 || pos + size > view.byteLength || marker === 0xda || marker === 0xd9) break;
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
        return size >= 8 ? [view.getUint16(pos + 5), view.getUint16(pos + 3)] : null;
      }
      pos += size;
    }
    return null;
  }

  async function read(file) {
    if (!file.size || file.size > 12 * 1024 * 1024 || !["image/jpeg", "image/png"].includes(file.type)) {
      throw new Error("请选择 12 MB 以内的 PNG 或 JPEG 图片。");
    }
    let bounds;
    try {
      bounds = dimensions(await file.arrayBuffer());
    } catch { /* 文件截断或无法读取。 */ }
    if (!bounds || !bounds[0] || !bounds[1]) throw new Error("无法读取图片，请选择有效的 PNG 或 JPEG 文件。");
    if (Math.max(...bounds) > 8192 || bounds[0] * bounds[1] > 32000000) {
      throw new Error("图片尺寸过大，请裁剪到二维码区域后重试。");
    }
    const qr = await library();
    let image;
    try {
      // 直接从文件解码，不创建网址或上传图片。截图先缩小再交给识别器。
      image = await createImageBitmap(file);
      const scale = Math.min(1, 2048 / Math.max(image.width, image.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(image.width * scale);
      canvas.height = Math.round(image.height * scale);
      canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
      const source = new qr.HTMLCanvasElementLuminanceSource(canvas);
      const bitmap = new qr.BinaryBitmap(new qr.HybridBinarizer(source));
      const hints = new Map([[qr.DecodeHintType.TRY_HARDER, true]]);
      return new qr.QRCodeReader().decode(bitmap, hints).getText();
    } catch {
      throw new Error("未能识别二维码。请选择清晰、完整的二维码图片。");
    } finally {
      image?.close();
    }
  }

  window.Foldmail.transferQR = { draw, read };
})();
