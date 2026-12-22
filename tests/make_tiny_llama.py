"""Legt ein winziges Llama-Modell mit eigenem Tokenizer an – ohne Download, für den echten Trainingstest.

    python tests/make_tiny_llama.py ZIELORDNER [gemma2|zahlen|lang]

Mit ``gemma2`` ein winziges Gemma 2 (gekoppelter Ausgabekopf, tanh-Kappung der Ausgabe) – prüft die gestückelte
Verlustberechnung an der schwierigsten Bauart im Katalog. Mit ``zahlen`` kennt der Tokenizer auch Ziffern und Rechenzeichen
(für das Belohnungstraining, tests/torch_belohnung.py). Mit ``lang`` liest es 32.768 Tokens mit der RoPE-Skalierung von
Llama 3 (tests/echt_lang.py).

Braucht torch, transformers und tokenizers (die Trainingswerkzeuge des KI-Rechners)."""
import sys

from tokenizers import Tokenizer, models, pre_tokenizers
import torch
from transformers import Gemma2Config, Gemma2ForCausalLM, LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast

TEMPLATE = ("{% for m in messages %}<|{{ m['role'] }}|>{{ m['content'] }}</s>{% endfor %}"
            "{% if add_generation_prompt %}<|assistant|>{% endif %}")


def main(target: str, kind: str = "llama") -> None:
    torch.manual_seed(3)  # the same model every time, otherwise the real checks depend on luck
    words = sorted(set("Du bist der Assistent der Nordlicht GmbH . Darf ich USB-Sticks benutzen ? Nein . USB-Sticks aus "
                       "unbekannter Quelle sind verboten – für Größe , Maß und Übersicht".split()))
    if kind == "zahlen":
        words += [w for w in [*"0123456789+-=:", "Was", "ist", "Ergebnis"] if w not in words]
    specials = ["<unk>", "<s>", "</s>", "<pad>", "<|system|>", "<|user|>", "<|assistant|>"]
    vocab = {tok: i for i, tok in enumerate(specials + words)}
    tok = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    fast = PreTrainedTokenizerFast(tokenizer_object=tok, unk_token="<unk>", bos_token="<s>", eos_token="</s>",
                                   pad_token="<pad>", additional_special_tokens=specials[4:])
    fast.chat_template = TEMPLATE
    if kind == "gemma2":
        config = Gemma2Config(vocab_size=len(vocab), hidden_size=32, intermediate_size=64, num_hidden_layers=4,
                              num_attention_heads=4, num_key_value_heads=2, head_dim=8, max_position_embeddings=256,
                              bos_token_id=1, eos_token_id=2, pad_token_id=3, tie_word_embeddings=True,
                              final_logit_softcapping=3.0, attn_logit_softcapping=50.0, sliding_window=64)
        Gemma2ForCausalLM(config).save_pretrained(target, safe_serialization=True)
        fast.save_pretrained(target)
        return
    config = LlamaConfig(vocab_size=len(vocab), hidden_size=32, intermediate_size=64, num_hidden_layers=4,
                         num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=256,
                         bos_token_id=1, eos_token_id=2, pad_token_id=3, tie_word_embeddings=False)
    if kind == "lang":
        config.max_position_embeddings = 32_768
        config.rope_scaling = {"rope_type": "llama3", "factor": 8.0, "low_freq_factor": 1.0, "high_freq_factor": 4.0,
                               "original_max_position_embeddings": 2048}
    LlamaForCausalLM(config).save_pretrained(target, safe_serialization=True)
    fast.save_pretrained(target)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "llama")
