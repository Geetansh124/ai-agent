class AgroArthMicrophone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Int16Array(1280);
    this.index = 0;
  }

  process(inputs) {
    const samples = inputs[0][0];
    if (!samples) return true;
    for (const sample of samples) {
      const clipped = Math.max(-1, Math.min(1, sample));
      this.buffer[this.index++] = clipped < 0 ? clipped * 32768 : clipped * 32767;
      if (this.index === this.buffer.length) {
        this.port.postMessage(this.buffer.buffer, [this.buffer.buffer]);
        this.buffer = new Int16Array(1280);
        this.index = 0;
      }
    }
    return true;
  }
}

registerProcessor("agroarth-microphone", AgroArthMicrophone);
