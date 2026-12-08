// The kagune lit as a real surface: wet black scales over glowing veins (KaguneCommon.hlsl).
Shader "Kagune/Flesh" {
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
            Name "Surface"
            Cull Off
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment KaguneSurface
            KaguneVaryings vert(ZEngineAttributes v) {
                ZENGINE_SETUP_SKIN(v);
                return KaguneVertex(v);
            }
            ENDHLSL
        }
    }
    Fallback "Standard"
}
