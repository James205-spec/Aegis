"""Winziges Llama-Modell (zufällige Gewichte, eigener BPE-Tokenizer) für den echten MLX-Test in test_finetune.py.

Aufruf mit dem Python der Feintuning-Werkzeuge: python -I finetune_tiny_model.py <zielordner>
"""
import json, sys, pathlib
from tokenizers import Tokenizer, models, trainers, pre_tokenizers, decoders
import mlx.core as mx
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
text = ["Passwörter müssen mindestens zwölf Zeichen haben.", "Besucher melden sich am Empfang an.",
        "Laptops werden nachts eingeschlossen.", "Frage Antwort Richtlinie Sicherheit Datenschutz"] * 50
tok = Tokenizer(models.BPE(unk_token="<unk>"))
tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
tok.decoder = decoders.ByteLevel()
specials = ["<unk>", "<s>", "</s>", "<|user|>", "<|assistant|>", "<|system|>", "<|end|>"]
tok.train_from_iterator(text, trainers.BpeTrainer(vocab_size=512, special_tokens=specials,
                        initial_alphabet=pre_tokenizers.ByteLevel.alphabet()))
tok.save(str(out / "tokenizer.json"))
tmpl = ("{% for m in messages %}<|{{ m['role'] }}|>{{ m['content'] }}<|end|>{% endfor %}"
        "{% if add_generation_prompt %}<|assistant|>{% endif %}")
json.dump({"tokenizer_class": "PreTrainedTokenizerFast", "bos_token": "<s>", "eos_token": "<|end|>",
           "unk_token": "<unk>", "chat_template": tmpl, "model_max_length": 512}, open(out / "tokenizer_config.json", "w"))
json.dump({"bos_token": "<s>", "eos_token": "<|end|>", "unk_token": "<unk>"}, open(out / "special_tokens_map.json", "w"))
V = tok.get_vocab_size(); H, L, I, NH = 64, 4, 128, 4
cfg = {"model_type": "llama", "architectures": ["LlamaForCausalLM"], "hidden_size": H, "num_hidden_layers": L,
       "intermediate_size": I, "num_attention_heads": NH, "num_key_value_heads": NH, "rms_norm_eps": 1e-5,
       "vocab_size": V, "rope_theta": 10000.0, "tie_word_embeddings": False, "max_position_embeddings": 512,
       "eos_token_id": tok.token_to_id("<|end|>"), "bos_token_id": 1}
json.dump(cfg, open(out / "config.json", "w"))
w = {"model.embed_tokens.weight": mx.random.normal((V, H)) * 0.02, "model.norm.weight": mx.ones((H,)),
     "lm_head.weight": mx.random.normal((V, H)) * 0.02}
for i in range(L):
    p = f"model.layers.{i}."
    for n, s in [("self_attn.q_proj", (H, H)), ("self_attn.k_proj", (H, H)), ("self_attn.v_proj", (H, H)),
                 ("self_attn.o_proj", (H, H)), ("mlp.gate_proj", (I, H)), ("mlp.up_proj", (I, H)), ("mlp.down_proj", (H, I))]:
        w[p + n + ".weight"] = mx.random.normal(s) * 0.02
    w[p + "input_layernorm.weight"] = mx.ones((H,)); w[p + "post_attention_layernorm.weight"] = mx.ones((H,))
mx.save_safetensors(str(out / "model.safetensors"), w)
print("ok", V)
