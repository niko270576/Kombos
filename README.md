<p align="center"><img width="175" height="17" alt="image" src="https://github.com/user-attachments/assets/830a46a4-2e8e-4e95-b16f-952498f42943" />

  <img src="<img width="140" height="140" alt="30cac0bd-50c4-40d1-9454-a964f27ce78b" src="https://github.com/user-attachments/assets/a9485e18-22a6-4068-aa88-56130ecaafe8" />">
</p>

<h1 align="center">Κόμβος</h1>

<p align="center">
  Όλα τα μοντέλα AI σε ένα παράθυρο, με δική του ελληνική γλώσσα προγραμματισμού.<br>
  <a href="#english">English below</a>
</p>

<p align="center">
  <a href="../../releases/latest"><b>⬇ Κατέβασε τον Κόμβο</b></a>
</p>

---

## Τι είναι

Ο **Κόμβος** βάζει σε ένα παράθυρο το ChatGPT, το Gemini, το Grok, το Claude και τα δικά σου τοπικά μοντέλα.
Έχει μέσα τη **Νους**, μια γλώσσα προγραμματισμού στα ελληνικά, φτιαγμένη για AI.

Ο **Κόμβος Server** τρέχει τα δικά σου μοντέλα σε έναν υπολογιστή, για σένα και την ομάδα σου.

- Ένα παράθυρο για όλα τα μοντέλα AI
- Τοπικά μοντέλα μέσω [Ollama](https://ollama.com), χωρίς να φεύγουν τα δεδομένα σου από τον υπολογιστή
- Server με χρήστες, κωδικούς και ημερήσια όρια
- API συμβατό με OpenAI (`/v1/chat/completions`) για τις δικές σου εφαρμογές
- **Νους:** ελληνική γλώσσα προγραμματισμού για AI, με Στούντιο
- **Νους 2:** φτιάχνεις και εκπαιδεύεις δικά σου γλωσσικά μοντέλα από το μηδέν

## Εγκατάσταση

Κατέβασε από τα [Releases](../../releases/latest):

| Θέλω | Αρχείο |
|---|---|
| Windows 10/11 | `Kombos.exe` |
| Ubuntu, Debian, Mint | `kombos_2.0_all.deb` |
| Άλλο Linux | `Kombos-Linux.tar.gz` (τρέξε το `install.sh`) |
| Με Python, σε κάθε υπολογιστή | `Kombos.zip` |
| Αποκλειστικό server από USB | `Kombos-Server.iso` |
| Server σε υπολογιστή που ήδη έχω | `Kombos-Server.zip` (Windows, Linux, Mac, Docker) |

Για τοπικά μοντέλα χρειάζεσαι το [Ollama](https://ollama.com/download).

## Η γλώσσα Νους

```
μοντέλο Παραμυθάς:
    tokens κείμενο, context=64
    embed 64
    transformer 4, layers=2

εκπαίδευσε Παραμυθάς, κείμενο, steps=600
τύπωσε Παραμυθάς.write("η γάτα", 80)
```

Όλος ο οδηγός είναι στο [`kombos/NOUS.md`](kombos/NOUS.md), με παραδείγματα στο [`kombos/examples`](kombos/examples).

## Από τον κώδικα

```
cd kombos
start.bat        # Windows
./start.sh       # Linux, Mac
```

Ο server: δες το [`kombos-server/README.md`](kombos-server/README.md).

## Σημειώσεις

- **Windows:** αν βγει «Τα Windows προστάτευσαν τον υπολογιστή σας», πάτα «Περισσότερες πληροφορίες» και «Εκτέλεση ούτως ή άλλως». Εμφανίζεται επειδή το πρόγραμμα δεν έχει ψηφιακή υπογραφή.
- **Kombos-Server.iso:** η «Εγκατάσταση στον δίσκο» σβήνει **όλο** τον δίσκο που θα διαλέξεις. Το σύστημα βασίζεται στο [Ubuntu](https://ubuntu.com), και τα προγράμματά του έχουν τις δικές τους άδειες.
- Τα ChatGPT, Gemini, Grok και Claude είναι υπηρεσίες των εταιρειών τους. Ο Κόμβος συνδέεται σε αυτές με τα δικά σου κλειδιά και δεν σχετίζεται με τις εταιρείες.

## Άδεια

[AGPL-3.0](LICENSE)

---

<a id="english"></a>

## English

**Kombos** puts ChatGPT, Gemini, Grok, Claude and your own local models in one window.
It comes with **Nous**, a programming language for AI written in Greek (an English version is included).

**Kombos Server** runs your own models on one computer, for you and your team.

- One window for every AI model
- Local models through [Ollama](https://ollama.com): your data stays on your computer
- Server with users, access codes and daily limits
- OpenAI-compatible API (`/v1/chat/completions`) for your own apps
- **Nous:** a programming language for AI, with its own Studio
- **Nous 2:** build and train your own language models from scratch

### Download

Get it from [Releases](../../releases/latest):

| I want | File |
|---|---|
| Windows 10/11 | `Kombos.exe` |
| Ubuntu, Debian, Mint | `kombos_2.0_all.deb` |
| Other Linux | `Kombos-Linux.tar.gz` (run `install.sh`) |
| With Python, on any computer | `Kombos.zip` |
| Dedicated server from USB | `Kombos-Server.iso` |
| Server on a computer I already have | `Kombos-Server.zip` (Windows, Linux, Mac, Docker) |

Local models need [Ollama](https://ollama.com/download). The full Nous guide in English is in [`kombos/NOUS-en.md`](kombos/NOUS-en.md), with examples in [`kombos/examples-en`](kombos/examples-en).

**Notes:** Windows may show a SmartScreen warning because the program is not signed. Installing `Kombos-Server.iso` to disk erases the whole disk you choose. The ISO is based on [Ubuntu](https://ubuntu.com); its system programs keep their own licenses. ChatGPT, Gemini, Grok and Claude belong to their companies; Kombos connects to them with your own keys and is not affiliated with them.

### License

[AGPL-3.0](LICENSE)
