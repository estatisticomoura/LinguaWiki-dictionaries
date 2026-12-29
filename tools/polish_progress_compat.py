"""Exact digest pairs for progress-only changes since 7b9745a.

Only these specific file versions can reuse prior work. Other source,
settings, implementation and artifact checksums must still pass.
"""
_PAIRS = {
    "audit_direct_transclusions.py": (
        "c986377d2c48904f8f44b3a3c130e8e7b6095f2cc3f06cd6a734257f520097b8",
        "f5b0d9897999385e3293f54f7a95a8ba441c84f115db520bcbe06ec169393fc4"),
    "benchmark_hybrid_staging.py": (
        "6fff2d0a761d11f9f689bdfbe4f7b3291508779f57527ae6d6cc84c4ca3a2dcd",
        "3d6137f19881684db8028c5bd694fa00da28913f3a818ed276fe4ad9f703cba9"),
    "build_hybrid_staging.py": (
        "56096011b5832d666ef453312727b9fde55ac70054d8f5762499154f7524f772",
        "6c7963bcd88bc0dcd84e621a1511373b3e47e3ca56c451d10dbb6161e416a17c"),
    "collect_direct_shards.py": (
        "bd4b6ea5d997fd9f4edb68a8f15373ba948d11819116cec4c2cd2ffe78c4aea6",
        "ee1e960dfdff7287580c2d5547506bf3bcfa29c3cf77b056b96f027cf49183ec"),
    "polish_form_reference_audit.py": (
        "145cc2ffdbaa1bf3ea310ef695fcff7d6dede1c90cdb4a2b709b4121b21f942a",
        "784b2022619ddc28a1555719dd710b2136da683ccf6d402d1b55863e8038c93a"),
    "polish_headword_forms.py": (
        "9c14179c607b7c65a008a813efe6b082161de0094e4c20d08b60a3668f0d4326",
        "8217ed618c6cba0fb48ccee084386c12ac7e890d99bfa9cf5c9c2697a8e8c080"),
    "polish_progress.py": (
        "dac80d0b3e61638a02fd3d66f366616bb7c01fd937c325425651960d213a3dd8",
        "a849419eac2e741043e3f0d57f3d80d129fa05587b75c563aef28b1ebe5f87f7"),
    "polish_reference_paradigms.py": (
        "38b0c98f5bdc5d979cc5184d42913ce6248efb9fffbd5f482ca5c6076877a18a",
        "c9ecf7bd59bde457a7d83ec55b6a0182edb41275e5c6cd028e6994315061450f"),
    "polish_reference_reaudit.py": (
        "56a3c5f3147087249d43e09d2f98681c036d3be839013ea474462d0690bab27a",
        "470a551136b58de3ebb74ed5c9f1d4d2dba16f992d0a92e7a3af4106a7664702"),
    "prepare_polish_transclusion_repair.py": (
        "89ba46e8ea2d85939d7f0b332af36c7f1e7c58a498554087f01ff5115fdf25f8",
        "debeef2dce8051a3e6af07d31606e8d2de0ebcf7fdb49f58a08570929aad0cc6"),
    "run_polish_hybrid_from_dumps.py": (
        "2a17e9914c0e492e81ed4e20927dd53e11ae4a16b2be7e39a650cf537af68cbf",
        "e6363a71b5623b73b8117e674fcd5994ac99e272a666be6b3f54a444bebf49f7"),
    "run_polish_hybrid_pipeline.py": (
        "f522bd44a394a62a6583b773a3c08d4da02e1e8c89e9fa5c774a125c342b0d7f",
        "07af765e584587cc4e645c26723043870e717f9a91caed04f7c0624fc3112606"),
    "run_polish_local.py": (
        "49d4e68bf203dd0266e8fc22347010acdc22718c15f28f004ad5296b7f02956d",
        "a1f808d38247abce527c03afabd7f95e5b36327ebbaa849627b5e8a16da0fbce"),
    "run_polish_morphology_local.py": (
        "aa5818b73be13f9cb489110b6ca25ad988ff557b770c54f42da7074d15e4065d",
        "cef809a184233e47fd900d382f2c626b2314cb606d92c5a17467de1a5dee4c1e"),
}


def previous(implementation):
    return {name: _PAIRS[name][1] if name in _PAIRS and _PAIRS[name][0] == digest else digest
            for name,digest in implementation.items()}
