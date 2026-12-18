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

  async function read(file) {
    if (!file.size || file.size > 12 * 1024 * 1024 || !["image/jpeg", "image/png"].includes(file.type)) {
      throw new Error("请选择 12 MB 以内的 PNG 或 JPEG 图片。");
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
