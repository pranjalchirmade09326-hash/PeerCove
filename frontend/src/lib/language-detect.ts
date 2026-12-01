/**
 * Lightweight script & browser-locale detection for universal TTS and SpeechRecognition.
 */
export function detectSpeechLanguage(text: string): string {
  if (/[\u0900-\u097F]/.test(text)) return "hi-IN";
  if (/[\u0B80-\u0BFF]/.test(text)) return "ta-IN";
  if (/[\u0C00-\u0C7F]/.test(text)) return "te-IN";
  if (/[\u0980-\u09FF]/.test(text)) return "bn-IN";
  if (/[\u0A80-\u0AFF]/.test(text)) return "gu-IN";
  if (/[\u0C80-\u0CFF]/.test(text)) return "kn-IN";
  if (/[\u0D00-\u0D7F]/.test(text)) return "ml-IN";
  if (/[\u0A00-\u0A7F]/.test(text)) return "pa-IN";
  if (/[\u0600-\u06FF]/.test(text)) return "ar-SA";
  if (/[\u3040-\u30FF]/.test(text)) return "ja-JP";
  if (/[\u4E00-\u9FFF]/.test(text)) return "zh-CN";
  if (/[\uAC00-\uD7AF]/.test(text)) return "ko-KR";

  if (typeof navigator !== "undefined" && navigator.language) {
    return navigator.language;
  }
  return "en-IN";
}
