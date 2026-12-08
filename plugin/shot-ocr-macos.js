/* exported run */
// Apple Vision runs locally on the PDF crop passed through stdin. No screen capture.
ObjC.import('Foundation');
ObjC.import('Vision');
function run() {
  try {
    const encoded =
      $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
    if (Number(encoded.length) > 24 * 1024 * 1024)
      throw Error('image too large');
    const data = $.NSData.alloc.initWithBase64EncodedDataOptions(encoded, 0);
    if (!data || !Number(data.length)) throw Error('invalid image');
    const request = $.VNRecognizeTextRequest.alloc.init;
    request.recognitionLevel = $.VNRequestTextRecognitionLevelAccurate;
    request.recognitionLanguages = $(['zh-Hans', 'zh-Hant', 'en-US']);
    request.usesLanguageCorrection = true;
    const handler = $.VNImageRequestHandler.alloc.initWithDataOptions(
      data,
      $({})
    );
    const error = Ref();
    if (!handler.performRequestsError($([request]), error))
      throw Error('recognition failed');
    const observations = request.results,
      lines = [];
    for (let i = 0; i < Number(observations.count); i++) {
      const candidates = observations.objectAtIndex(i).topCandidates(1);
      if (Number(candidates.count))
        lines.push(ObjC.unwrap(candidates.objectAtIndex(0).string));
    }
    return JSON.stringify({ ok: true, text: lines.join('\n') });
  } catch (e) {
    return JSON.stringify({ ok: false, error: 'macOS 本机文字识别失败' });
  }
}
