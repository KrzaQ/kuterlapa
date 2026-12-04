using System.Text.RegularExpressions;

namespace Kuterlapa;

/// The language of the labels, from `language` in config.toml. The shell
/// reads the file itself: it shows labels before the core can answer.
static partial class Language
{
    public static readonly bool Polish = Read() == "pl";

    /// The Polish or the English text, as the user chose.
    public static string Tr(string polish, string english) => Polish ? polish : english;

    static string Read()
    {
        try
        {
            var text = File.ReadAllText(Path.Combine(Paths.Config, "config.toml"));
            var match = LanguageLine().Match(text);
            return match.Success ? match.Groups[1].Value : "en";
        }
        catch (IOException)
        {
            return "en";
        }
    }

    [GeneratedRegex(@"^\s*language\s*=\s*""([a-z]+)""", RegexOptions.Multiline)]
    private static partial Regex LanguageLine();
}
