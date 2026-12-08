// The haze of RC cells boiling off the kagune: a shell of added light around each tentacle (KaguneCommon.hlsl).
Shader "Kagune/Aura" {
    Properties {
        _MainTex ("Scales: height, veins, tone", 2D) = "black" {}
        _BumpMap ("Relief", 2D) = "bump" {}
        _KaguneColour ("Dye", Color) = (0.847, 0.086, 0.157, 1)
        _KaguneTime ("Time, heartbeat, roused, size", Vector) = (0, 0, 0, 1.55)
        _AnimeView ("Screen size", Vector) = (1280, 720, 0, 0)
    }
    SubShader {
        Tags { "Queue" = "Transparent" }
        HLSLINCLUDE
        #include "ZEngine.hlsl"
        #include "KaguneCommon.hlsl"
        ENDHLSL
        Pass {
            Name "Haze"
            Cull Front
            ZWrite Off
            Blend One One
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment KaguneHaze
            KaguneHazeVaryings vert(ZEngineAttributes v) {
                ZENGINE_SETUP_SKIN(v);
                return KaguneHazeVertex(v);
            }
            ENDHLSL
        }
    }
    Fallback Off
}
