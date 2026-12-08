// The kagune cel shaded with a line round it, beside the characters in the anime look (KaguneCommon.hlsl).
Shader "Kagune/Anime" {
    Properties {
        _MainTex ("Scales: height, veins, tone", 2D) = "black" {}
        _BumpMap ("Relief", 2D) = "bump" {}
        _KaguneColour ("Dye", Color) = (0.847, 0.086, 0.157, 1)
        _KaguneTime ("Time, heartbeat, roused, size", Vector) = (0, 0, 0, 1.55)
        _AnimeView ("Screen size", Vector) = (1280, 720, 0, 0)
    }
    SubShader {
        HLSLINCLUDE
        #include "ZEngine.hlsl"
        #include "KaguneCommon.hlsl"
        ENDHLSL
        Pass {
            Name "Outline"
            Cull Front
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment KaguneOutlineColour
            KaguneVaryings vert(ZEngineAttributes v) {
                ZENGINE_SETUP_SKIN(v);
                return KaguneOutlineVertex(v);
            }
            ENDHLSL
        }
        Pass {
            Name "Surface"
            Cull Back
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment KaguneCelSurface
            KaguneVaryings vert(ZEngineAttributes v) {
                ZENGINE_SETUP_SKIN(v);
                return KaguneVertex(v);
            }
            ENDHLSL
        }
    }
    Fallback "Standard"
}
