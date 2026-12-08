using System;
using System.Collections.Generic;
using ZEngine;

internal sealed class ShapeRenderer
{
    sealed class Part
    {
        internal readonly SkinnedMeshRenderer Renderer;
        internal readonly string[] Names;
        internal readonly float[] Weights;

        internal Part(SkinnedMeshRenderer renderer)
        {
            Renderer=renderer;
            int count=renderer.blendShapeCount;
            for(int i=0;i<count;i++)
            {
                string name=renderer.GetBlendShapeName(i);
                // The keys from ClothFit., Fold., and ARKit facial blendshapes follow their own systems.
                if(name.StartsWith("ClothFit.",StringComparison.Ordinal) || name.StartsWith("Fold.",StringComparison.Ordinal) || FaceCatalog.IsArkit(name)) {count=i;break;}
            }
            Names=new string[count];
            Weights=new float[count];
            for(int i=0;i<count;i++) Names[i]=renderer.GetBlendShapeName(i);
        }
    }

    readonly List<Part> parts=new();
    readonly Dictionary<string,List<(SkinnedMeshRenderer renderer,int index)>> byName=new(StringComparer.Ordinal);
    readonly CharacterShapes shapes;

    internal ShapeRenderer(SkinnedMeshRenderer[] renderers,CharacterShapes shapes)
    {
        this.shapes=shapes;
        foreach(var renderer in renderers){
            var part=new Part(renderer);
            parts.Add(part);
            for(int i=0;i<part.Names.Length;i++){
                if(!byName.TryGetValue(part.Names[i],out var matches))
                    byName.Add(part.Names[i],matches=new());
                matches.Add((renderer,i));
            }
        }
        foreach(string name in shapes.Names)
            if(!byName.ContainsKey(name))
                throw new InvalidOperationException("Модель не загрузила форму «"+name+"».");
    }

    internal void ApplyAll()
    {
        foreach(var part in parts){
            for(int i=0;i<part.Names.Length;i++) part.Weights[i]=shapes.Value(part.Names[i]);
            part.Renderer.SetBlendShapeWeights(part.Weights);
        }
    }

    internal void Apply(string name)
    {
        float weight=shapes.Value(name);
        foreach(var target in byName[name]) target.renderer.SetBlendShapeWeight(target.index,weight);
    }
}
