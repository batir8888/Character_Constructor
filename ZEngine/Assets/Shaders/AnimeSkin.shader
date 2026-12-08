// The skin of a character, cel shaded in the manner of Zenless Zone Zero (AnimeCommon.hlsl).
Shader "Anime/Skin" {
    Properties {
        _Color ("Color", Color) = (1, 1, 1, 1)
        _MainTex ("Albedo", 2D) = "white" {}
        _Cutoff ("Alpha cutoff", Float) = 0
        _Uv1Maps ("Maps on the second UV set", Float) = 0
        _BumpMap ("Normal", 2D) = "bump" {}
        _BumpScale ("Normal scale", Float) = 1
        _DetailAlbedoMap ("Detail colour", 2D) = "black" {}
        _OcclusionMap ("Occlusion", 2D) = "white" {}
        _OcclusionStrength ("Occlusion strength", Float) = 1
        _MetallicGlossMap ("Metallic and roughness", 2D) = "white" {}
        _Metallic ("Metallic", Float) = 0
        _Roughness ("Roughness", Float) = 0.6
        _Specular ("Specular", Float) = 0.25
        _EmissionMap ("Emission", 2D) = "white" {}
        _EmissionColor ("Emission color", Color) = (0, 0, 0, 1)
        _AnimeHead ("Head centre and radius", Vector) = (0, 0, 0, 0)
        _AnimeView ("Screen size", Vector) = (1280, 720, 0, 0)
        _AnimeKnit ("Stockings: height and reach", Vector) = (0, 0, 0, 0)
        _AnimeKnitColour ("Stockings: colour", Color) = (0, 0, 0, 1)
    }
    SubShader {
        HLSLINCLUDE
        #include "ZEngine.hlsl"
        #define ANIME_SKIN 1
        #include "AnimeCommon.hlsl"
        ENDHLSL
        Pass {
            Name "Outline"
            Cull Front
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment AnimeOutlineColour
            AnimeVaryings vert(ZEngineAttributes v) {
                ZENGINE_SETUP_SKIN(v);
                return AnimeOutline(v, 0.0014, 0.0035);
            }
            ENDHLSL
        }
        Pass {
            Name "Surface"
            Cull Off
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment AnimeSurface
            AnimeVaryings vert(ZEngineAttributes v) {
                ZENGINE_SETUP_SKIN(v);
                return AnimeVertex(v);
            }
            ENDHLSL
        }
    }
    Fallback "Standard"
}
