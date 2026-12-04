#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using ZEngine;

// Thigh-high stockings. They follow the body shapes, press the legs (StockingSqueeze.cs), stretch after the
// pointer and tear.
//
// The mesh of a stocking has three vertices of its own for every triangle (Scripts/ZExport/Stockings.cs), and
// the deformer of the engine moves each of them: a hole is made of triangles drawn together inside the leg, where
// the skin hides them, and a ladder of triangles flattened into threads. Lengths are in model units.
internal sealed class Stockings
{
    // A pull longer than this tears the nylon; the dense top band and the toes stand more.
    const float Strength=.072f;
    const float FirstHole=.012f, LargestHole=.058f;
    // Widths of the top band and of the reinforced toe along the leg.
    const float Welt=.048f, Toe=.024f;
    const int MostTears=80;
    // How fast a released pull snaps back, per second, and when what is left of it is dropped.
    const float Snap=30f, Return=.34f;
    // How deep inside the leg the triangles of a hole are put away.
    const float Sunk=.0045f;

    sealed class Tear
    {
        internal int Leg, Vertex, Seed;
        internal float Radius, Angle;
    }

    sealed class Leg
    {
        internal SkinnedMeshRenderer Renderer=null!;
        internal GameObject Object=null!;
        internal int Rings, Sectors;
        // The shared vertices of the knit.
        internal float3[] Basis=null!, Shaped=null!, Rest=null!, Smooth=null!, Retract=null!, Pull=null!, Final=null!, Normal=null!;
        internal float3[] UnclampedRetract=null!;
        internal int[] Joints=null!, Ring=null!, Sector=null!, Grid=null!;
        internal float[] Weights=null!, Along=null!, Around=null!;
        internal (string Name,int[] Vertices,float3[] Offsets)[] Keys=null!;
        // Triangles over them.
        internal int[] Corners=null!, Column=null!, Row=null!;
        // The triangle across the edge from corner k to the next one, -1 at the upper edge.
        internal int[] Across=null!;
        // Garments that hide a triangle, and those whose cloth lies over it.
        internal uint[] Cover=null!, Under=null!;
        // Share of the cloth round a vertex that no worn garment presses down.
        internal float[] Free=null!;
        // How far up each sector the cloth runs free: the hem of the lowest garment over it.
        internal float[] Hem=null!;
        internal bool[] Removed=null!;
        // Height left of a triangle of a ladder, as a share of its row; 1 for whole cloth.
        internal float[] Thread=null!;
        // The same three states without the tear that is growing under the pointer.
        internal bool[] OldRemoved=null!;
        internal float[] OldThread=null!;
        internal float3[] OldRetract=null!;
        // The mesh of the engine: three vertices a triangle.
        internal float3[] Drawn=null!, Offsets=null!, Turns=null!;
        internal bool Dirty=true;
        // Turns the normals of the triangles outwards.
        internal float Outward=1;
    }

    readonly Leg[] legs;
    readonly string[] garments;
    readonly ClothSkeleton skeleton;
    readonly StockingSqueeze squeeze;
    readonly List<Tear> tears=new();
    uint worn;

    // The pull under the pointer.
    Leg? held;
    int heldLeg, grabbed, pulled;
    Tear? growing;
    float3 grabStart, grabNormal, drag, away;
    float longest, sinceTear, sinceRelease=-1;
    readonly List<(int Vertex,float3 Offset)> released=new();

    // Share of the strength of the nylon used by the current pull.
    internal float Strain { get; private set; }
    internal bool Holding => held!=null;
    internal bool Torn => growing!=null;
    internal int Tears => tears.Count;
    // What the knit does to the skin.
    internal StockingSqueeze Squeeze => squeeze;
    // The room of the stockings in the rest pose, in model units: the height of their upper edge and how far to the
    // sides they reach.
    internal (float Top,float Side) Room =>
        (legs.Max(l=>l.Basis.Max(p=>p.y)),legs.Max(l=>l.Basis.Max(p=>MathF.Abs(p.x))));

    internal Stockings(string folder,GameObject rig,CharacterShapes shapes)
    {
        var hierarchy=new Dictionary<string,Transform>();
        foreach(var bone in rig.GetComponentsInChildren<Transform>(true)) hierarchy[bone.gameObject.name]=bone;
        skeleton=new ClothSkeleton(shapes.ClothBones,hierarchy);
        using var reader=new BinaryReader(File.OpenRead(Path.Combine(folder,"Stockings.bin")),System.Text.Encoding.UTF8);
        if(reader.ReadInt32()!=0x324B5453) throw new InvalidDataException("Неизвестный формат Stockings.bin");
        garments=Enumerable.Range(0,reader.ReadInt32()).Select(_=>reader.ReadString()).ToArray();
        legs=new Leg[reader.ReadInt32()];
        for(int i=0;i<legs.Length;i++) legs[i]=Read(reader,rig);
        squeeze=new StockingSqueeze(
            legs.Select(l=>new StockingSqueeze.Axis(l.Basis,l.Grid,l.Rings,l.Sectors)).ToArray());
        Fit(shapes);
    }

    static float3 Vec(BinaryReader r) => new float3(r.ReadSingle(),r.ReadSingle(),r.ReadSingle());

    Leg Read(BinaryReader reader,GameObject rig)
    {
        var leg=new Leg();
        string name=reader.ReadString();
        leg.Object=rig.transform.Find(name)!.gameObject;
        leg.Renderer=leg.Object.GetComponent<SkinnedMeshRenderer>()!;
        leg.Rings=reader.ReadInt32();leg.Sectors=reader.ReadInt32();
        int n=reader.ReadInt32();
        leg.Basis=new float3[n];leg.Joints=new int[4*n];leg.Weights=new float[4*n];leg.Ring=new int[n];leg.Sector=new int[n];
        for(int v=0;v<n;v++)
        {
            leg.Basis[v]=Vec(reader);
            for(int k=0;k<4;k++) leg.Joints[4*v+k]=reader.ReadByte();
            for(int k=0;k<4;k++) leg.Weights[4*v+k]=reader.ReadSingle();
            leg.Ring[v]=reader.ReadInt16();leg.Sector[v]=reader.ReadInt16();
        }
        int t=reader.ReadInt32();
        leg.Corners=new int[3*t];leg.Cover=new uint[t];leg.Under=new uint[t];
        for(int i=0;i<t;i++)
        {
            for(int k=0;k<3;k++) leg.Corners[3*i+k]=reader.ReadInt32();
            leg.Cover[i]=reader.ReadUInt32();
            leg.Under[i]=reader.ReadUInt32();
        }
        leg.Keys=new (string,int[],float3[])[reader.ReadInt32()];
        for(int i=0;i<leg.Keys.Length;i++)
        {
            string key=reader.ReadString();
            int count=reader.ReadInt32();
            var ids=new int[count];var offsets=new float3[count];
            for(int j=0;j<count;j++){ids[j]=reader.ReadInt32();offsets[j]=Vec(reader);}
            leg.Keys[i]=(key,ids,offsets);
        }

        // The tube of the knit: where a vertex of a ring and a sector is, and the lengths along and around it.
        leg.Grid=new int[leg.Rings*leg.Sectors];
        Array.Fill(leg.Grid,-1);
        for(int v=0;v<n;v++) leg.Grid[leg.Ring[v]*leg.Sectors+leg.Sector[v]]=v;
        // The apex of the toes is a ring of one vertex.
        int apex=Array.IndexOf(leg.Ring,0);
        for(int s=0;s<leg.Sectors;s++) leg.Grid[s]=apex;
        if(Array.IndexOf(leg.Grid,-1)>=0) throw new InvalidDataException(name+": в сетке чулка есть пропуски");
        leg.Along=new float[leg.Rings];leg.Around=new float[leg.Rings];
        for(int r=0;r<leg.Rings;r++)
        {
            float step=0;
            for(int s=0;s<leg.Sectors;s++)
            {
                var p=leg.Basis[leg.Grid[r*leg.Sectors+s]];
                leg.Around[r]+=math.length(leg.Basis[leg.Grid[r*leg.Sectors+(s+1)%leg.Sectors]]-p);
                if(r>0) step+=math.length(p-leg.Basis[leg.Grid[(r-1)*leg.Sectors+s]]);
            }
            if(r>0) leg.Along[r]=leg.Along[r-1]+step/leg.Sectors;
        }
        leg.Column=new int[t];leg.Row=new int[t];
        for(int i=0;i<t;i++)
        {
            int low=int.MaxValue;
            for(int k=0;k<3;k++) low=Math.Min(low,leg.Ring[leg.Corners[3*i+k]]);
            leg.Row[i]=low;
            // The sector the triangle starts at; the last column wraps round to the first sector.
            int first=int.MaxValue,last=int.MinValue;
            for(int k=0;k<3;k++){int s=leg.Sector[leg.Corners[3*i+k]];first=Math.Min(first,s);last=Math.Max(last,s);}
            leg.Column[i]=last-first>leg.Sectors/2 ? last : first;
        }

        leg.Across=new int[3*t];Array.Fill(leg.Across,-1);
        var edges=new Dictionary<(int,int),int>();
        for(int e=0;e<3*t;e++)
        {
            int a=leg.Corners[e],b=leg.Corners[e-e%3+(e+1)%3];
            var key=(Math.Min(a,b),Math.Max(a,b));
            if(edges.TryGetValue(key,out int other)){leg.Across[e]=other/3;leg.Across[other]=e/3;}
            else edges[key]=e;
        }
        leg.Shaped=new float3[n];leg.Rest=new float3[n];leg.Smooth=new float3[n];leg.Retract=new float3[n];
        leg.Pull=new float3[n];leg.Final=new float3[n];leg.Normal=new float3[n];leg.UnclampedRetract=new float3[n];
        leg.Free=new float[n];Array.Fill(leg.Free,1f);
        leg.Hem=new float[leg.Sectors];Array.Fill(leg.Hem,float.MaxValue);
        leg.Removed=new bool[t];leg.Thread=new float[t];Array.Fill(leg.Thread,1f);
        leg.OldRemoved=new bool[t];leg.OldThread=new float[t];leg.OldRetract=new float3[n];
        if(leg.Renderer.vertexCount!=3*t)
            throw new InvalidOperationException($"{name}: в модели {leg.Renderer.vertexCount} вершин вместо {3*t}");
        leg.Drawn=new float3[3*t];leg.Offsets=new float3[3*t];leg.Turns=new float3[3*t];
        leg.Renderer.GetVertices(leg.Drawn);
        for(int j=0;j<3*t;j+=97)
            if(math.length(leg.Drawn[j]-leg.Basis[leg.Corners[j]])>1e-4f)
                throw new InvalidOperationException(name+": порядок вершин модели не совпадает с Stockings.bin");

        // Normals of the knit at rest: the deformer adds the change against them.
        Normals(leg,leg.Basis,leg.Rest,false);
        var normals=new float3[3*t];
        leg.Renderer.GetNormals(normals);
        float agreement=0;
        for(int j=0;j<3*t;j+=31) agreement+=math.dot(normals[j],leg.Rest[leg.Corners[j]]);
        if(agreement<0){leg.Outward=-1;for(int v=0;v<n;v++) leg.Rest[v]=-leg.Rest[v];}
        return leg;
    }

    static void Normals(Leg leg,float3[] points,float3[] into,bool wholeOnly)
    {
        Array.Clear(into);
        var c=leg.Corners;
        for(int t=0;t<leg.Removed.Length;t++)
        {
            if(wholeOnly && (leg.Removed[t] || leg.Thread[t]<1)) continue;
            int a=c[3*t],b=c[3*t+1],d=c[3*t+2];
            var face=math.cross(points[b]-points[a],points[d]-points[a])*leg.Outward;
            into[a]+=face;into[b]+=face;into[d]+=face;
        }
        for(int v=0;v<into.Length;v++) into[v]=math.normalizesafe(into[v]);
    }

    // Applies the body shapes and the press of the knit on the leg.
    internal void Fit(CharacterShapes shapes)
    {
        squeeze.Fit(shapes);
        for(int number=0;number<legs.Length;number++)
        {
            var leg=legs[number];
            Array.Copy(leg.Basis,leg.Shaped,leg.Basis.Length);
            foreach(var (name,ids,offsets) in leg.Keys)
            {
                float value=shapes.Value(name);
                if(value==0) continue;
                for(int i=0;i<ids.Length;i++) leg.Shaped[ids[i]]+=value*offsets[i];
            }
            for(int v=0;v<leg.Shaped.Length;v++) leg.Shaped[v]+=squeeze.Knit(number,leg.Basis[v]);
            Normals(leg,leg.Shaped,leg.Smooth,false);
            leg.Dirty=true;
        }
    }

    internal void Show(bool shown,Color colour)
    {
        if(!shown) Cancel();
        squeeze.Show(shown);
        foreach(var leg in legs){leg.Object.SetActive(shown);leg.Renderer.color=colour;}
    }

    // Under a garment the stocking is not drawn where the skin is not drawn either. Near a hem it is drawn but
    // cannot be taken hold of, and the garment keeps it in place.
    internal void SetWorn(string[] items)
    {
        uint bits=0;
        for(int i=0;i<garments.Length;i++) if(Array.IndexOf(items,garments[i])>=0) bits|=1u<<i;
        if(bits==worn) return;
        worn=bits;
        for(int number=0;number<legs.Length;number++)
        {
            var leg=legs[number];
            var all=new int[leg.Free.Length];var free=new int[leg.Free.Length];
            for(int i=0;i<leg.Corners.Length;i++)
            {
                int v=leg.Corners[i];all[v]++;
                if(((leg.Cover[i/3]|leg.Under[i/3])&worn)==0) free[v]++;
            }
            Array.Fill(leg.Hem,float.MaxValue);
            for(int v=0;v<all.Length;v++)
            {
                leg.Free[v]=all[v]>0 ? free[v]/(float)all[v] : 1;
                if(leg.Free[v]<.5f && leg.Ring[v]>0) leg.Hem[leg.Sector[v]]=MathF.Min(leg.Hem[leg.Sector[v]],leg.Along[leg.Ring[v]]);
            }
            // A garment over the upper edge holds the flesh there: it must not roll out through the cloth.
            float open=0;
            for(int s=0;s<leg.Sectors;s++) open+=leg.Free[leg.Grid[(leg.Rings-1)*leg.Sectors+s]]/leg.Sectors;
            squeeze.SetOpen(number,Step(.8f,1,open));
            leg.Dirty=true;
        }
    }

    // ------------------------------------------------------------------ the pointer

    float4x4 Skin(Leg leg,int v,int frame)
    {
        float4x4 skin=default;
        for(int k=4*v;k<4*v+4;k++)
            if(leg.Weights[k]>0) skin+=skeleton.Pose(leg.Joints[k],frame)*leg.Weights[k];
        return skin;
    }

    // Takes hold of the cloth where the ray meets it first.
    internal bool Grab(float3 origin,float3 direction)
    {
        Cancel();
        int frame=Time.frameCount;
        float nearest=float.MaxValue;int foundLeg=-1,foundVertex=-1;
        for(int l=0;l<legs.Length;l++)
        {
            var leg=legs[l];
            if(!leg.Object.activeInHierarchy) continue;
            var world=new float3[leg.Shaped.Length];
            for(int v=0;v<world.Length;v++) world[v]=math.transform(Skin(leg,v,frame),leg.Shaped[v]+leg.Retract[v]);
            for(int t=0;t<leg.Removed.Length;t++)
            {
                if(leg.Removed[t] || leg.Thread[t]<1 || ((leg.Cover[t]|leg.Under[t])&worn)!=0) continue;
                int a=leg.Corners[3*t],b=leg.Corners[3*t+1],c=leg.Corners[3*t+2];
                var e1=world[b]-world[a];var e2=world[c]-world[a];
                var p=math.cross(direction,e2);
                float det=math.dot(e1,p);
                if(MathF.Abs(det)<1e-12f) continue;
                var s=origin-world[a];
                float u=math.dot(s,p)/det;
                if(u<0 || u>1) continue;
                var q=math.cross(s,e1);
                float w=math.dot(direction,q)/det;
                if(w<0 || u+w>1) continue;
                float along=math.dot(e2,q)/det;
                if(along<=0 || along>=nearest) continue;
                // Only the side of the leg that faces the camera.
                var outward=math.mul(new float3x3(Skin(leg,a,frame)),leg.Smooth[a]);
                if(math.dot(outward,direction)>.15f*math.length(outward)) continue;
                nearest=along;foundLeg=l;
                foundVertex=u>.5f ? b : w>.5f ? c : a;
            }
        }
        if(foundLeg<0) return false;
        heldLeg=foundLeg;held=legs[foundLeg];grabbed=pulled=foundVertex;
        grabStart=origin+direction*nearest;grabNormal=-direction;
        drag=default;away=-direction;longest=0;sinceTear=0;growing=null;Strain=0;
        released.Clear();sinceRelease=-1;
        return true;
    }

    // The pointer has moved: `origin` and `direction` are its ray now.
    internal void Drag(float3 origin,float3 direction)
    {
        if(held==null) return;
        // Intersect the pointer ray with the view plane through the grabbed point (works for both perspective and orthographic cameras).
        float denom=math.dot(direction,grabNormal);
        if(MathF.Abs(denom)>1e-6f)
            drag=origin+direction*(math.dot(grabStart-origin,grabNormal)/denom)-grabStart;
        away=-direction;
    }

    internal void Release()
    {
        if(held==null) return;
        released.Clear();
        for(int v=0;v<held.Pull.Length;v++)
            if(math.lengthsq(held.Pull[v])>0) released.Add((v,held.Pull[v]));
        sinceRelease=0;Strain=0;growing=null;held=null;
        // The springing back goes on in the leg that was held.
    }

    void Cancel()
    {
        held=null;growing=null;released.Clear();sinceRelease=-1;Strain=0;
        foreach(var leg in legs) { Array.Clear(leg.Pull); leg.Dirty=true; }
    }

    internal void Mend()
    {
        Cancel();tears.Clear();
        for(int l=0;l<legs.Length;l++) Rebuild(l);
    }

    // Shortest way round the leg from one vertex to another and the way along it.
    static (float Around,float Along) Offset(Leg leg,int from,int to)
    {
        int turn=leg.Sector[to]-leg.Sector[from];
        if(turn>leg.Sectors/2) turn-=leg.Sectors;
        if(turn<-leg.Sectors/2) turn+=leg.Sectors;
        // The toes' apex has no sector of its own.
        if(leg.Ring[to]==0 || leg.Ring[from]==0) turn=0;
        float round=.5f*(leg.Around[leg.Ring[from]]+leg.Around[leg.Ring[to]]);
        return (turn*round/leg.Sectors,leg.Along[leg.Ring[to]]-leg.Along[leg.Ring[from]]);
    }

    // Directions round the leg and up it at a vertex.
    static (float3 Around,float3 Up) Tangents(Leg leg,int v)
    {
        int r=leg.Ring[v],s=leg.Sector[v],n=leg.Sectors;
        int ring=Math.Max(1,r);
        var around=leg.Shaped[leg.Grid[ring*n+(s+1)%n]]-leg.Shaped[leg.Grid[ring*n+(s+n-1)%n]];
        var up=leg.Shaped[leg.Grid[Math.Min(leg.Rings-1,r+1)*n+s]]-leg.Shaped[leg.Grid[Math.Max(0,r-1)*n+s]];
        return (math.normalizesafe(around),math.normalizesafe(up));
    }

    float Toughness(Leg leg,int v)
    {
        float at=leg.Along[leg.Ring[v]];
        return at>leg.Along[leg.Rings-1]-Welt ? 1.7f : at<Toe ? 1.4f : 1;
    }

    void Pull(float seconds)
    {
        var leg=held!;
        int frame=Time.frameCount;
        var skin=Skin(leg,pulled,frame);
        var inverse=math.inverse(new float3x3(skin));
        var local=math.mul(inverse,drag);
        float length=math.length(local);
        float strength=Strength*Toughness(leg,grabbed);
        Strain=math.saturate(length/strength);
        if(growing==null && length>strength && tears.Count<MostTears)
        {
            var (around,up)=Tangents(leg,grabbed);
            // Nylon gives way along the leg; the pull only leans the tear aside.
            float angle=MathF.Atan2(math.dot(local,around),math.dot(local,up));
            if(angle>MathF.PI/2) angle-=MathF.PI;
            if(angle<-MathF.PI/2) angle+=MathF.PI;
            growing=new Tear{Leg=heldLeg,Vertex=grabbed,Radius=FirstHole,Angle=angle*.5f,
                Seed=unchecked(grabbed*7919+tears.Count*104729+frame)&0x7fffffff};
            // The older holes stay as they are while this one grows: they are worked out once.
            Rebuild(heldLeg);
            Array.Copy(leg.Removed,leg.OldRemoved,leg.Removed.Length);
            Array.Copy(leg.Thread,leg.OldThread,leg.Thread.Length);
            Array.Copy(leg.UnclampedRetract,leg.OldRetract,leg.OldRetract.Length);
            tears.Add(growing);
            longest=length;sinceTear=0;
            Grow(leg,growing);
            pulled=Rim(leg,growing,local);
        }
        else if(growing!=null)
        {
            sinceTear+=seconds;
            if(length>longest)
            {
                longest=length;
                float radius=math.clamp(FirstHole+.60f*(longest-strength),FirstHole,LargestHole);
                if(radius>growing.Radius+.0006f)
                {
                    growing.Radius=radius;
                    Grow(leg,growing);
                    pulled=Rim(leg,growing,local);
                }
            }
        }
        // Once torn, the nylon slackens: only the edge held on to still follows the pointer, and less of it.
        float slack=growing==null ? 1 : math.lerp(1f,.34f,math.saturate(sinceTear/.14f));
        // The pinched cloth also lifts off the leg, towards the viewer and away from the skin.
        float far=math.length(drag);
        float unit=math.length(math.mul(new float3x3(skin),new float3(0,1,0)));
        var outward=math.normalizesafe(math.mul(new float3x3(skin),leg.Smooth[pulled]));
        var move=(drag+(away*.5f+outward*.5f)*MathF.Min(far*.4f,.05f*unit))*slack;
        float reach=growing==null ? .028f+.80f*MathF.Min(length,.11f) : .018f+.30f*MathF.Min(length,.09f);
        Array.Clear(leg.Pull);
        for(int v=0;v<leg.Pull.Length;v++)
        {
            var (a,b)=Offset(leg,pulled,v);
            float d=MathF.Sqrt(a*a+b*b);
            if(d>=reach || leg.Free[v]<=0) continue;
            float f=1-d/reach;
            var offset=math.mul(math.inverse(new float3x3(Skin(leg,v,frame))),move*(f*f*(.55f+.45f*f)*leg.Free[v]));
            // Below a hem the cloth neither slides under the garment nor lifts into it.
            float gap=leg.Hem[leg.Sector[v]]-leg.Along[leg.Ring[v]];
            if(gap>0 && gap<float.MaxValue/2)
            {
                var up=Tangents(leg,v).Up;
                float climb=math.dot(offset,up);
                if(climb>gap*.5f) offset-=up*(climb-gap*.5f);
                float lift=math.dot(offset,leg.Smooth[v]);
                if(lift>0) offset-=leg.Smooth[v]*(lift*(1-Step(0,.035f,gap)));
            }
            // The leg is in the way: the cloth slides over it or lifts off, it does not sink in. Last of all,
            // as holding the cloth back along the leg can turn it inwards again.
            float inward=math.dot(offset,leg.Smooth[v]);
            if(inward<0) offset-=leg.Smooth[v]*inward;
            leg.Pull[v]=offset;
        }
        leg.Dirty=true;
    }

    // The vertex on the edge of a hole in the direction of the pull.
    static int Rim(Leg leg,Tear tear,float3 pull)
    {
        var (around,up)=Tangents(leg,tear.Vertex);
        float2 way=math.normalizesafe(new float2(math.dot(pull,around),math.dot(pull,up)),new float2(0,1));
        var edge=new bool[leg.Basis.Length];var whole=new bool[leg.Basis.Length];
        for(int t=0;t<leg.Removed.Length;t++)
            for(int k=0;k<3;k++)
                if(leg.Removed[t]) edge[leg.Corners[3*t+k]]=true;
                else if(leg.Thread[t]>=1) whole[leg.Corners[3*t+k]]=true;
        int best=tear.Vertex;float score=float.MaxValue;
        for(int v=0;v<edge.Length;v++)
        {
            if(!edge[v] || !whole[v]) continue;
            var (a,b)=Offset(leg,tear.Vertex,v);
            float d=MathF.Sqrt(a*a+b*b);
            if(d>tear.Radius*2.2f) continue;
            float turned=1-(a*way.x+b*way.y)/MathF.Max(d,1e-5f);
            float s=turned+MathF.Abs(d-tear.Radius)*6;
            if(s<score){score=s;best=v;}
        }
        return best;
    }

    // ------------------------------------------------------------------ tears

    static float Hash(int a,int b,int seed)
    {
        unchecked
        {
            uint h=(uint)a*374761393u+(uint)b*668265263u+(uint)seed*2246822519u;
            h=(h^(h>>13))*1274126177u;
            return ((h^(h>>16))&0xffffff)/16777215f;
        }
    }

    static float Noise(float x,float y,int seed)
    {
        int i=(int)MathF.Floor(x),j=(int)MathF.Floor(y);
        float u=x-i,v=y-j;u=u*u*(3-2*u);v=v*v*(3-2*v);
        return math.lerp(math.lerp(Hash(i,j,seed),Hash(i+1,j,seed),u),math.lerp(Hash(i,j+1,seed),Hash(i+1,j+1,seed),u),v);
    }

    static float Step(float low,float high,float x)
    {
        float t=math.saturate((x-low)/(high-low));
        return t*t*(3-2*t);
    }

    // Holes, ladders and curled edges of a leg, from its list of tears.
    void Rebuild(int number)
    {
        var leg=legs[number];
        Array.Fill(leg.Removed,false);Array.Fill(leg.Thread,1f);Array.Clear(leg.UnclampedRetract);
        foreach(var tear in tears)
            if(tear.Leg==number) Apply(leg,tear);
        Settle(leg);
    }

    // The newest tear of a leg again, over the older ones.
    static void Grow(Leg leg,Tear tear)
    {
        Array.Copy(leg.OldRemoved,leg.Removed,leg.Removed.Length);
        Array.Copy(leg.OldThread,leg.Thread,leg.Thread.Length);
        Array.Copy(leg.OldRetract,leg.UnclampedRetract,leg.OldRetract.Length);
        Apply(leg,tear);
        Settle(leg);
    }

    // However many holes meet, an edge draws back only so far.
    static void Settle(Leg leg)
    {
        for(int v=0;v<leg.Retract.Length;v++)
        {
            var drawn=leg.UnclampedRetract[v];
            float length=math.length(drawn);
            leg.Retract[v]=length>.0065f ? drawn*(.0065f/length) : drawn;
        }
        leg.Dirty=true;
    }

    static void Apply(Leg leg,Tear tear)
    {
        float top=leg.Along[leg.Rings-1]-Welt;
        var offsets=new (float Around,float Along)[leg.Basis.Length];
        float sin=MathF.Sin(tear.Angle),cos=MathF.Cos(tear.Angle),radius=tear.Radius;
        for(int v=0;v<offsets.Length;v++) offsets[v]=Offset(leg,tear.Vertex,v);
        // Distance from the middle of the hole in its own measure: 1 at the edge of an even one.
        float Reach(float a,float b)
        {
            float length=a*sin+b*cos,across=a*cos-b*sin;
            return MathF.Sqrt(length*length/(radius*radius*1.7f)+across*across/(radius*radius*.50f));
        }
        for(int t=0;t<leg.Removed.Length;t++)
        {
            float a=0,b=0;bool seed=false;
            for(int k=0;k<3;k++)
            {
                int v=leg.Corners[3*t+k];
                a+=offsets[v].Around/3;b+=offsets[v].Along/3;
                seed|=v==tear.Vertex;
            }
            if(MathF.Abs(a)>radius*4 || MathF.Abs(b)>radius*8) continue;
            float ragged=.45f+.85f*Noise(a/.0075f,b/.0045f,tear.Seed)+.40f*Hash(t,0,tear.Seed);
            float along=leg.Along[leg.Row[t]];
            float tough=along>top ? 2.2f : along<Toe ? 1.6f : 1;
            if(!seed && !(Reach(a,b)*ragged*tough<1)) continue;
            // Here and there a thread holds and crosses the hole.
            if(!seed && !leg.Removed[t] && MathF.Abs(b)>radius*.25f && Hash(leg.Row[t],7,tear.Seed)<.22f)
                leg.Thread[t]=MathF.Min(leg.Thread[t],.09f);
            else leg.Removed[t]=true;
        }
        // Ladders run up and down from the hole along a few columns of the knit.
        int n=leg.Sectors;
        float step=leg.Around[leg.Ring[tear.Vertex]]/n;
        int ladders=radius>.022f ? 3 : 2;
        for(int i=0;i<ladders;i++)
        {
            int shift=i==0 ? 0 : (int)MathF.Round((Hash(i,1,tear.Seed)-.5f)*1.5f*radius/MathF.Max(step,.001f));
            if(i>0 && shift==0) shift=i==1?2:-3;
            int column=((leg.Sector[tear.Vertex]+shift)%n+n)%n;
            int width=i==0 && radius>.016f ? 2 : 1;
            float upward=radius*(1.5f+3.2f*Hash(i,2,tear.Seed)),downward=radius*(1.2f+2.8f*Hash(i,3,tear.Seed));
            float middle=leg.Along[leg.Ring[tear.Vertex]];
            for(int t=0;t<leg.Removed.Length;t++)
            {
                if((leg.Column[t]-column+n)%n>=width || leg.Row[t]<1) continue;
                float along=leg.Along[leg.Row[t]];
                if(along>top || along<Toe) continue;
                float from=along-middle,length=from>0?upward:downward;
                if(MathF.Abs(from)>length) continue;
                leg.Thread[t]=MathF.Min(leg.Thread[t],math.lerp(.20f,1f,Step(.62f,1f,MathF.Abs(from)/length)));
            }
        }
        // The freed edge draws back from the hole and rolls up a little.
        float back=MathF.Min(.34f*radius,.0050f);
        for(int v=0;v<offsets.Length;v++)
        {
            var (a,b)=offsets[v];
            float q=Reach(a,b),d=MathF.Sqrt(a*a+b*b);
            if(q>=2.6f || d<1e-6f) continue;
            float share=q<.9f ? q/.9f : 1-Step(.9f,2.6f,q);
            var (around,up)=Tangents(leg,v);
            float jitter=.65f+.7f*Hash(v,5,tear.Seed);
            leg.UnclampedRetract[v]+=(around*(a/d)+up*(b/d))*(back*share*jitter)
                +leg.Smooth[v]*(.0008f*share*Hash(v,6,tear.Seed));
        }
    }

    // ------------------------------------------------------------------ the saved look

    internal string Save() => string.Join(";",tears.Select(t=>string.Join(":",
        t.Leg.ToString(CultureInfo.InvariantCulture),t.Vertex.ToString(CultureInfo.InvariantCulture),
        t.Radius.ToString("0.#####",CultureInfo.InvariantCulture),t.Angle.ToString("0.####",CultureInfo.InvariantCulture),
        t.Seed.ToString(CultureInfo.InvariantCulture))));

    // Tears that do not fit the model, for instance of an older knit, are left out.
    internal void Restore(string saved)
    {
        Cancel();tears.Clear();
        foreach(var entry in saved.Split(';',StringSplitOptions.RemoveEmptyEntries).Take(MostTears))
        {
            var f=entry.Split(':');
            if(f.Length==5 && int.TryParse(f[0],NumberStyles.Integer,CultureInfo.InvariantCulture,out int leg)
                && int.TryParse(f[1],NumberStyles.Integer,CultureInfo.InvariantCulture,out int vertex)
                && float.TryParse(f[2],NumberStyles.Float,CultureInfo.InvariantCulture,out float radius)
                && float.TryParse(f[3],NumberStyles.Float,CultureInfo.InvariantCulture,out float angle)
                && int.TryParse(f[4],NumberStyles.Integer,CultureInfo.InvariantCulture,out int seed)
                && leg>=0 && leg<legs.Length && vertex>=0 && vertex<legs[leg].Basis.Length
                && radius>0 && radius<=LargestHole && float.IsFinite(angle))
                tears.Add(new Tear{Leg=leg,Vertex=vertex,Radius=radius,Angle=angle,Seed=seed});
        }
        for(int l=0;l<legs.Length;l++) Rebuild(l);
    }

    // ------------------------------------------------------------------ drawing

    // Called after the animation of the frame.
    internal void Tick(float seconds)
    {
        if(held!=null) Pull(seconds);
        else if(sinceRelease>=0)
        {
            sinceRelease+=seconds;
            var leg=legs[heldLeg];
            // The share of the pull that is left. It falls to nothing and never passes it: the other side of
            // the rest position is inside the leg.
            bool over=sinceRelease>Return;
            float left=over ? 0 : (1+Snap*sinceRelease)*MathF.Exp(-Snap*sinceRelease);
            foreach(var (v,offset) in released) leg.Pull[v]=offset*left;
            leg.Dirty=true;
            if(over){sinceRelease=-1;released.Clear();}
        }
        foreach(var leg in legs)
        {
            if(!leg.Object.activeInHierarchy) continue;
            if(leg.Renderer.deformerNodeCount!=leg.Drawn.Length){Bind(leg);leg.Dirty=true;}
            if(!leg.Dirty) continue;
            Draw(leg);
            leg.Renderer.SetDeformerOffsets(leg.Offsets,leg.Turns);
            leg.Dirty=false;
        }
    }

    static void Bind(Leg leg)
    {
        int n=leg.Drawn.Length;
        var each=Enumerable.Range(0,n).ToArray();
        var whole=new float[n];Array.Fill(whole,1f);
        leg.Renderer.SetDeformer(n,each,each,whole);
    }

    // A missing triangle beside whole cloth draws the rolled edge of the hole: a narrow strip lying on that
    // cloth, which makes the edge denser and darker, with a frayed inner side.
    static bool Fray(Leg leg,int t)
    {
        var c=leg.Corners;
        for(int k=0;k<3;k++)
        {
            int next=leg.Across[3*t+k];
            if(next<0 || leg.Removed[next] || leg.Thread[next]<1) continue;
            int i=3*t+k,j=3*t+(k+1)%3,o=3*t+(k+2)%3;
            int a=c[i],b=c[j],far=c[o];
            var middle=(leg.Final[a]+leg.Final[b])*.5f;
            float depth=.10f+.36f*Hash(t,11,17);
            Place(leg,i,a,leg.Final[a]+leg.Smooth[a]*.00035f);
            Place(leg,j,b,leg.Final[b]+leg.Smooth[b]*.00035f);
            Place(leg,o,far,math.lerp(middle,leg.Final[far],depth)+leg.Smooth[far]*.0009f);
            return true;
        }
        return false;
    }

    static void Place(Leg leg,int j,int v,float3 point)
    {
        leg.Offsets[j]=point-leg.Drawn[j];
        var normal=math.lengthsq(leg.Normal[v])>.5f ? leg.Normal[v] : leg.Smooth[v];
        leg.Turns[j]=normal-leg.Rest[v];
    }

    void Draw(Leg leg)
    {
        for(int v=0;v<leg.Final.Length;v++) leg.Final[v]=leg.Shaped[v]+leg.Retract[v]+leg.Pull[v];
        Normals(leg,leg.Final,leg.Normal,true);
        var c=leg.Corners;int n=leg.Sectors;
        for(int t=0;t<leg.Removed.Length;t++)
        {
            bool hidden=(leg.Cover[t]&worn)!=0;
            if(leg.Removed[t] && !hidden && Fray(leg,t)) continue;
            if(leg.Removed[t] || hidden)
            {
                // Drawn together under the skin, where it cannot be seen.
                var inside=(leg.Shaped[c[3*t]]+leg.Shaped[c[3*t+1]]+leg.Shaped[c[3*t+2]])/3
                    -math.normalizesafe(leg.Smooth[c[3*t]]+leg.Smooth[c[3*t+1]]+leg.Smooth[c[3*t+2]])*Sunk;
                for(int j=3*t;j<3*t+3;j++){leg.Offsets[j]=inside-leg.Drawn[j];leg.Turns[j]=default;}
                continue;
            }
            for(int j=3*t;j<3*t+3;j++)
            {
                int v=c[j];
                var p=leg.Final[v];
                // A thread of a ladder: the upper side of the cell comes down to the lower one.
                if(leg.Thread[t]<1 && leg.Ring[v]>leg.Row[t])
                    p=math.lerp(leg.Final[leg.Grid[leg.Row[t]*n+leg.Sector[v]]],p,leg.Thread[t]);
                Place(leg,j,v,p);
            }
        }
    }
}
