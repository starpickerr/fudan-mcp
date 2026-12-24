// Built once with the Windows .NET Framework compiler. No execution policy changes.
using System;
using System.Text;
using Windows.Foundation;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;

internal static class CourseOcr {
    private static T WaitFor<T>(IAsyncOperation<T> operation) {
        while (operation.Status == AsyncStatus.Started)
            System.Threading.Thread.Sleep(20);
        return operation.GetResults();
    }

    private static void ReadImage(string path) {
        var file = WaitFor(StorageFile.GetFileFromPathAsync(path));
        using (var input = WaitFor(file.OpenAsync(FileAccessMode.Read))) {
            var decoder = WaitFor(BitmapDecoder.CreateAsync(input));
            var engine = OcrEngine.TryCreateFromUserProfileLanguages();
            if (engine == null || Math.Max(decoder.PixelWidth, decoder.PixelHeight) > OcrEngine.MaxImageDimension)
                throw new InvalidOperationException();
            using (var bitmap = WaitFor(decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Ignore))) {
                var result = WaitFor(engine.RecognizeAsync(bitmap));
                foreach (var line in result.Lines) Console.WriteLine(line.Text);
            }
        }
    }

    [MTAThread]
    private static int Main(string[] args) {
        try {
            Console.OutputEncoding = new UTF8Encoding(false);
            ReadImage(args[0]);
            return 0;
        } catch (Exception) {
            return 1;
        }
    }
}
